"""Owner-validated Operational Status publication and reconciliation for Memory rebuilds."""

from __future__ import annotations

from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from threading import Lock

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.common.memory_corpus.coordination import (
    try_acquire_memory_active_generation_shared_scope_fence,
)
from branespace.kernel.domain.extensions.runtime import Job, JobState
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorizationState,
    MemoryRevectorizeJobMetadata,
)
from branespace.kernel.domain.memory.revectorization_primitives import (
    MEMORY_REVECTORIZE_JOB_TYPE,
)
from branespace.kernel.domain.substrate.branes import RelationTargetType
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.operational_failures import (
    FailureEvidence,
    FailureObservation,
    OperationalFailureConflict,
    OperationalStatusUnavailable,
    RecoveryAction,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.memory.corpus import MemoryCorpusOwner
from branespace.kernel.ports.memory.memory_revectorizations import (
    MemoryRevectorizeJobAuthorizationRecord,
)
from branespace.kernel.ports.memory.native_vector_layouts import (
    MemoryNativeVectorLayoutProvisioner,
    MemoryNativeVectorLayoutRequest,
    MemoryNativeVectorOutcomeUnknown,
    MemoryNativeVectorPreconditionUnavailable,
    MemoryNativeVectorReadinessUnavailable,
    MemoryNativeVectorStep,
    MemoryNativeVectorStepReceipt,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

from .commands import report_publication_failure, service_for_session

MEMORY_REVECTORIZATION_OPERATION = "memory.revectorize.v1"
MEMORY_NATIVE_CHECK_ACTION_ID = "check_memory_native_step"
MEMORY_NATIVE_CHECK_CAPABILITY_ID = "operational.recovery.inspect.v1"
MEMORY_NATIVE_STEP_DIAGNOSTIC_CODES: dict[MemoryNativeVectorStep, str] = {
    "table": "memory_layout_table_unconfirmed",
    "grant": "memory_layout_grant_unconfirmed",
    "index": "memory_index_unconfirmed",
}
DIAGNOSTIC_CODE_TO_NATIVE_STEP: dict[str, MemoryNativeVectorStep] = {
    code: step for step, code in MEMORY_NATIVE_STEP_DIAGNOSTIC_CODES.items()
}
NATIVE_STEP_DIAGNOSTIC_CODE_SET = frozenset(DIAGNOSTIC_CODE_TO_NATIVE_STEP)
_NATIVE_LAYOUT_EVENT_SOURCE = "kernel.storage.native_vector_layout"
_NATIVE_LAYOUT_ACTOR_ID = "local.node.operator"
_NATIVE_LAYOUT_ENTERED_EVENT_TYPE = "kernel.storage.native_vector_layout.entered.v1"
_NATIVE_LAYOUT_SETTLED_EVENT_TYPE = "kernel.storage.native_vector_layout.settled.v1"
_RECONCILIATION_PAGE_SIZE = 100

_INFLIGHT_CHECK_LOCK = Lock()
_INFLIGHT_CHECK_REQUEST_IDS: set[str] = set()


@contextmanager
def track_inflight_memory_native_check(request_id: str):
    """Record one in-process active verification so live reconciliation never stomps it."""
    with _INFLIGHT_CHECK_LOCK:
        _INFLIGHT_CHECK_REQUEST_IDS.add(request_id)
    try:
        yield
    finally:
        with _INFLIGHT_CHECK_LOCK:
            _INFLIGHT_CHECK_REQUEST_IDS.discard(request_id)


def is_memory_native_check_inflight(request_id: str) -> bool:
    with _INFLIGHT_CHECK_LOCK:
        return request_id in _INFLIGHT_CHECK_REQUEST_IDS


@dataclass(frozen=True, slots=True)
class MemoryRevectorizationFailureContext:
    """Content-free collection target projected from durable rebuild owner state."""

    job_id: str
    provider_id: str
    plugin_id: str
    scope_id: str


def memory_revectorization_problem_key(job_id: str) -> str:
    return f"memory_revectorization:{job_id}"


def memory_native_step_action(record: MemoryRevectorizeJobAuthorizationRecord) -> RecoveryAction:
    return RecoveryAction(
        action_id=MEMORY_NATIVE_CHECK_ACTION_ID,
        capability_id=MEMORY_NATIVE_CHECK_CAPABILITY_ID,
        plugin_id=record.provider_plugin_id,
        binding_id=record.authorization_digest,
        target_id=record.job_id,
        label_key=MEMORY_NATIVE_CHECK_ACTION_ID,
        mode="reconcile",
        expected_revision=record.acquisition_generation,
    )


def memory_revectorization_status_context(
    session,
    failure,
) -> MemoryRevectorizationFailureContext | None:
    """Return collection target facts for a Memory rebuild operational warning."""
    if getattr(failure, "operation", None) != MEMORY_REVECTORIZATION_OPERATION:
        return None
    try:
        job = session.runtime.get_job(failure.scope_id)
        if type(job) is not Job or job.job_type != MEMORY_REVECTORIZE_JOB_TYPE:
            return None
        metadata = MemoryRevectorizeJobMetadata.from_payload(job.payload)
        payload = metadata.payload
        return MemoryRevectorizationFailureContext(
            job_id=job.id,
            provider_id=payload["provider"]["provider_id"],
            plugin_id=payload["provider"]["provider_plugin_id"],
            scope_id=payload["memory_scope"]["memory_scope_id"],
        )
    except Exception:
        # Optional context cannot hide the recorded issue.
        return None


def _terminal_evidence(
    *,
    job: Job | None,
    record: MemoryRevectorizeJobAuthorizationRecord | None,
) -> tuple[FailureEvidence, ...] | None:
    if (
        type(job) is not Job
        or type(record) is not MemoryRevectorizeJobAuthorizationRecord
        or record.state is not MemoryRevectorizeJobAuthorizationState.INVALIDATED
    ):
        return None
    from branespace.app.services.memory.revectorizations.execution.driver import (
        _terminal_records_match,
    )

    if not _terminal_records_match(job=job, record=record):
        return None
    return (
        FailureEvidence(
            RelationTargetType.JOB,
            job.id,
            f"{job.state.value}:{record.acquisition_generation}",
        ),
    )


def _native_event_matches(
    *,
    event: Event | None,
    job_id: str,
    authorization_digest: str,
    step: MemoryNativeVectorStep,
    phase: str,
    expected_history_payload: dict | None = None,
) -> bool:
    if type(event) is not Event:
        return False
    expected_type = (
        _NATIVE_LAYOUT_ENTERED_EVENT_TYPE
        if phase == "entered"
        else _NATIVE_LAYOUT_SETTLED_EVENT_TYPE
    )
    payload = event.payload
    if (
        event.source != _NATIVE_LAYOUT_EVENT_SOURCE
        or event.actor_id != _NATIVE_LAYOUT_ACTOR_ID
        or event.event_type != expected_type
        or payload.get("job_id") != job_id
        or payload.get("authorization_digest") != authorization_digest
        or payload.get("step") != step
    ):
        return False
    if expected_history_payload is not None and "history" in payload:
        return payload.get("history") == expected_history_payload
    return True


def _native_step_evidence(
    *,
    record: MemoryRevectorizeJobAuthorizationRecord,
    event: Event,
) -> tuple[FailureEvidence, ...]:
    return (
        FailureEvidence(
            RelationTargetType.JOB,
            record.job_id,
            record.authorization_digest,
        ),
        FailureEvidence(
            RelationTargetType.EVENT,
            event.id,
            str(event.sequence),
        ),
    )


def _observation_matches_current_unresolved(
    *,
    observation: FailureObservation,
    record: MemoryRevectorizeJobAuthorizationRecord,
    unresolved_event: Event | None,
) -> bool:
    job_evidence = tuple(
        item
        for item in observation.evidence
        if item.target_type is RelationTargetType.JOB and item.target_id == record.job_id
    )
    if len(job_evidence) != 1 or job_evidence[0].revision != record.authorization_digest:
        return False
    event_evidence = tuple(
        item for item in observation.evidence if item.target_type is RelationTargetType.EVENT
    )
    if not event_evidence:
        return unresolved_event is None
    if len(event_evidence) != 1 or type(unresolved_event) is not Event:
        return False
    return event_evidence[0].target_id == unresolved_event.id and event_evidence[0].revision == str(
        unresolved_event.sequence
    )


def _has_clear_native_check_custody(
    *,
    app_home: Path | None,
    record: MemoryRevectorizeJobAuthorizationRecord | None,
    request_id: str,
) -> bool:
    """Confirm no live verifier holds this request or Memory scope custody."""
    if is_memory_native_check_inflight(request_id):
        return False
    if app_home is None or record is None:
        return True
    try:
        fence = try_acquire_memory_active_generation_shared_scope_fence(
            app_home=resolve_home(app_home),
            provider_plugin_id=record.provider_plugin_id,
            memory_scope_id=record.memory_scope_id,
        )
    except Exception:
        return False
    if fence is None:
        return False
    with suppress(BaseException):
        fence.release()
    return True


def _resolve_active_with_terminal(
    *,
    service,
    active,
    terminal: tuple[FailureEvidence, ...],
    scope,
    app_home: Path | None = None,
    record: MemoryRevectorizeJobAuthorizationRecord | None = None,
):
    """Resolve an active failure for a confirmed terminal Job, settling any dead check first."""
    target = active
    last_request = target.last_request
    if (
        last_request is not None
        and last_request.action.action_id == MEMORY_NATIVE_CHECK_ACTION_ID
        and last_request.status in ("pending", "outcome_unknown")
    ):
        if not _has_clear_native_check_custody(
            app_home=app_home,
            record=record,
            request_id=last_request.request_id,
        ):
            return None
        if last_request.status == "pending":
            target = service.record_recovery_result(
                request_id=last_request.request_id,
                status="inconclusive",
                evidence=target.evidence,
                resolves=False,
                scope=scope,
            )
        else:
            target = service.record_recovery_result(
                request_id=last_request.request_id,
                status="succeeded",
                evidence=terminal,
                resolves=True,
                reconciles=True,
                scope=scope,
            )
            if not target.active:
                return target
    return service.resolve_failure(
        failure_id=target.failure_id,
        expected_revision=target.revision,
        evidence=terminal,
        scope=scope,
    )


def publish_memory_revectorization_unresolved_observation(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider,
    observation: object,
    expected_history=None,
):
    """Publish only when durable owner state inside the transaction confirms live uncertainty."""
    if (
        type(observation) is not FailureObservation
        or observation.operation != MEMORY_REVECTORIZATION_OPERATION
        or observation.outcome != "outcome_unknown"
        or observation.problem_key != memory_revectorization_problem_key(observation.scope_id)
    ):
        return None
    from branespace.app.services.memory.revectorizations.execution.acquisition import (
        _MemoryRevectorizationJobAcquisitionLane,
        _revalidate_loaded_job_authorization,
    )
    from branespace.app.services.memory.revectorizations.execution.dispatch_fence import (
        find_unresolved_embedding_dispatch,
    )

    job_id = observation.scope_id
    try:
        with storage_provider.session() as session:
            service, transactions, store = service_for_session(
                session, expected_history=expected_history
            )
            with transactions.transaction() as scope:
                job = session.runtime.get_job(job_id)
                record = session.memory_authorizations.get(job_id)
                terminal = _terminal_evidence(job=job, record=record)
                if terminal is not None:
                    active = store.get_active(observation.problem_key)
                    if active is not None:
                        with suppress(OperationalFailureConflict):
                            _resolve_active_with_terminal(
                                service=service,
                                active=active,
                                terminal=terminal,
                                scope=scope,
                                app_home=app_home,
                                record=record,
                            )
                    return None
                if (
                    record is None
                    or record.state is not MemoryRevectorizeJobAuthorizationState.ACTIVE
                ):
                    return None
                try:
                    _revalidate_loaded_job_authorization(
                        job=job,
                        record=record,
                        lane=_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH,
                    )
                except Exception:
                    return None
                unresolved, unresolved_event = find_unresolved_embedding_dispatch(
                    session,
                    job_id=job_id,
                    authorization_digest=record.authorization_digest,
                    acquisition_generation=record.acquisition_generation,
                )
                if not unresolved or not _observation_matches_current_unresolved(
                    observation=observation,
                    record=record,
                    unresolved_event=unresolved_event,
                ):
                    return None
                return service.observe_failure(observation, scope=scope)
    except Exception as error:
        report_publication_failure(
            app_home,
            error,
            stage="observation",
            report_digest=observation.receipt_id,
            report_reference=f"job:{job_id}",
        )
        return None


def publish_memory_revectorization_native_step_observation(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider,
    job_id: str,
    step: MemoryNativeVectorStep,
    intent_event_id: str,
    expected_acquisition_generation: int,
    expected_history=None,
):
    """Publish durable native-DDL uncertainty only from verified canonical intent inside TX."""
    diagnostic_code = MEMORY_NATIVE_STEP_DIAGNOSTIC_CODES.get(step)
    if diagnostic_code is None:
        return None
    from branespace.app.services.memory.revectorizations.execution.acquisition import (
        _MemoryRevectorizationJobAcquisitionLane,
        _revalidate_loaded_job_authorization,
    )

    problem_key = memory_revectorization_problem_key(job_id)
    try:
        with storage_provider.session() as session:
            service, transactions, store = service_for_session(
                session, expected_history=expected_history
            )
            with transactions.transaction() as scope:
                job = session.runtime.get_job(job_id)
                record = session.memory_authorizations.get(job_id)
                terminal = _terminal_evidence(job=job, record=record)
                if terminal is not None:
                    active = store.get_active(problem_key)
                    if active is not None:
                        with suppress(OperationalFailureConflict):
                            _resolve_active_with_terminal(
                                service=service,
                                active=active,
                                terminal=terminal,
                                scope=scope,
                                app_home=app_home,
                                record=record,
                            )
                    return None
                if (
                    record is None
                    or record.state is not MemoryRevectorizeJobAuthorizationState.ACTIVE
                    or record.acquisition_generation != expected_acquisition_generation
                ):
                    return None
                try:
                    _revalidate_loaded_job_authorization(
                        job=job,
                        record=record,
                        lane=_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH,
                    )
                except Exception:
                    return None
                owner = MemoryCorpusOwner(record.provider_plugin_id, record.memory_scope_id)
                rebuild = session.memory_corpus.read_rebuild(owner=owner, job_id=job_id)
                expected_phase = "ready" if step == "index" else "building"
                if rebuild is None or rebuild.state != expected_phase:
                    return None
                intent_event = session.events.get_event(intent_event_id)
                if not _native_event_matches(
                    event=intent_event,
                    job_id=job_id,
                    authorization_digest=record.authorization_digest,
                    step=step,
                    phase="entered",
                ):
                    return None
                observation = FailureObservation(
                    problem_key=problem_key,
                    plugin_id=record.provider_plugin_id,
                    operation=MEMORY_REVECTORIZATION_OPERATION,
                    scope_id=job_id,
                    diagnostic_code=diagnostic_code,
                    evidence=_native_step_evidence(record=record, event=intent_event),
                    actions=(memory_native_step_action(record),),
                    outcome="outcome_unknown",
                )
                return service.observe_failure(observation, scope=scope)
    except Exception as error:
        report_publication_failure(
            app_home,
            error,
            stage="observation",
            report_reference=f"job:{job_id}",
        )
        return None


def resolve_memory_revectorization_native_step_failure(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider,
    job_id: str,
    receipt: MemoryNativeVectorStepReceipt,
    expected_history=None,
):
    """Resolve an active native-step failure only from verified canonical settlement proof."""
    if type(receipt) is not MemoryNativeVectorStepReceipt or receipt.job_id != job_id:
        return None
    problem_key = memory_revectorization_problem_key(job_id)
    expected_code = MEMORY_NATIVE_STEP_DIAGNOSTIC_CODES[receipt.step]
    try:
        if not _has_active_failure_readonly(
            storage_provider=storage_provider,
            problem_key=problem_key,
            expected_history=expected_history,
        ):
            return None
        with storage_provider.session() as session:
            service, transactions, store = service_for_session(
                session, expected_history=expected_history
            )
            with transactions.transaction() as scope:
                active = store.get_active(problem_key)
                if (
                    active is None
                    or active.operation != MEMORY_REVECTORIZATION_OPERATION
                    or active.diagnostic_code != expected_code
                ):
                    return None
                job = session.runtime.get_job(job_id)
                record = session.memory_authorizations.get(job_id)
                if (
                    type(job) is not Job
                    or job.job_type != MEMORY_REVECTORIZE_JOB_TYPE
                    or job.state not in (JobState.QUEUED, JobState.RUNNING)
                    or type(record) is not MemoryRevectorizeJobAuthorizationRecord
                    or record.state is not MemoryRevectorizeJobAuthorizationState.ACTIVE
                ):
                    return None
                settled = session.events.get_event(receipt.completion_event_id)
                if not _native_event_matches(
                    event=settled,
                    job_id=job_id,
                    authorization_digest=record.authorization_digest,
                    step=receipt.step,
                    phase="settled",
                ):
                    return None
                evidence = _native_step_evidence(record=record, event=settled)
                last_request = active.last_request
                if last_request is not None and last_request.status in (
                    "pending",
                    "outcome_unknown",
                ):
                    if (
                        last_request.action.action_id != MEMORY_NATIVE_CHECK_ACTION_ID
                        or is_memory_native_check_inflight(last_request.request_id)
                    ):
                        return None
                    return service.record_recovery_result(
                        request_id=last_request.request_id,
                        status="succeeded",
                        evidence=evidence,
                        resolves=True,
                        reconciles=True,
                        scope=scope,
                    )
                return service.resolve_failure(
                    failure_id=active.failure_id,
                    expected_revision=active.revision,
                    evidence=evidence,
                    scope=scope,
                )
    except OperationalFailureConflict:
        return None
    except Exception as error:
        report_publication_failure(app_home, error, stage="resolution")
        return None


def _require_native_step_target(
    action: RecoveryAction,
    *,
    session,
    expected_step: MemoryNativeVectorStep | None = None,
) -> tuple[MemoryRevectorizeJobAuthorizationRecord, MemoryNativeVectorLayoutRequest, str]:
    if (
        action.action_id != MEMORY_NATIVE_CHECK_ACTION_ID
        or action.capability_id != MEMORY_NATIVE_CHECK_CAPABILITY_ID
        or action.mode != "reconcile"
    ):
        raise OperationalStatusUnavailable("Memory index check action is invalid.")
    job = session.runtime.get_job(action.target_id)
    record = session.memory_authorizations.get(action.target_id)
    if (
        type(job) is not Job
        or job.job_type != MEMORY_REVECTORIZE_JOB_TYPE
        or job.state not in (JobState.QUEUED, JobState.RUNNING)
        or type(record) is not MemoryRevectorizeJobAuthorizationRecord
        or record.state is not MemoryRevectorizeJobAuthorizationState.ACTIVE
        or record.provider_plugin_id != action.plugin_id
        or record.authorization_digest != action.binding_id
        or record.acquisition_generation != action.expected_revision
    ):
        raise OperationalStatusUnavailable("Memory rebuild target changed.")
    owner = MemoryCorpusOwner(record.provider_plugin_id, record.memory_scope_id)
    rebuild = session.memory_corpus.read_rebuild(owner=owner, job_id=record.job_id)
    if rebuild is None or rebuild.state not in ("building", "ready"):
        raise OperationalStatusUnavailable("Memory rebuild generation is unavailable.")
    if expected_step is not None:
        expected_phase = "ready" if expected_step == "index" else "building"
        if rebuild.state != expected_phase:
            raise OperationalStatusUnavailable("Memory rebuild phase changed.")
    request = MemoryNativeVectorLayoutRequest(
        record.job_id,
        record.authorization_digest,
        record.acquisition_generation,
        rebuild.target.generation_pin,
    )
    return record, request, rebuild.state


def memory_native_step_action_is_current(action: RecoveryAction, *, session, failure=None) -> bool:
    """Side-effect-free projection check for Operational Status action availability."""
    try:
        expected_step = (
            None
            if failure is None
            else DIAGNOSTIC_CODE_TO_NATIVE_STEP.get(failure.diagnostic_code)
        )
        if failure is not None and expected_step is None:
            return False
        _require_native_step_target(action, session=session, expected_step=expected_step)
        return True
    except Exception:
        return False


def preflight_memory_native_step_check(
    owner,
    action: RecoveryAction,
    *,
    native_vector_layouts: MemoryNativeVectorLayoutProvisioner | None,
    failure=None,
) -> tuple[MemoryRevectorizeJobAuthorizationRecord, MemoryNativeVectorLayoutRequest, str]:
    if native_vector_layouts is None:
        raise OperationalStatusUnavailable("Memory native vector verification is unavailable.")
    expected_step = (
        None if failure is None else DIAGNOSTIC_CODE_TO_NATIVE_STEP.get(failure.diagnostic_code)
    )
    if failure is not None and expected_step is None:
        raise OperationalStatusUnavailable("Memory native verification target changed.")
    return _require_native_step_target(action, session=owner.session, expected_step=expected_step)


def memory_native_step_resolution_is_current(
    action: RecoveryAction,
    evidence: tuple[FailureEvidence, ...],
    *,
    failure,
    session,
    expected_history_payload: dict | None = None,
) -> bool:
    """Revalidate custody, authorization and exact settled event inside result transaction."""
    try:
        step = DIAGNOSTIC_CODE_TO_NATIVE_STEP.get(failure.diagnostic_code)
        if step is None or failure.operation != MEMORY_REVECTORIZATION_OPERATION:
            return False
        if (
            failure.problem_key != memory_revectorization_problem_key(action.target_id)
            or failure.scope_id != action.target_id
        ):
            return False
        record, _request, _phase = _require_native_step_target(
            action, session=session, expected_step=step
        )
        if len(evidence) != 2:
            return False
        job_item, event_item = evidence
        if (
            job_item.target_type is not RelationTargetType.JOB
            or job_item.target_id != record.job_id
            or job_item.revision != record.authorization_digest
            or event_item.target_type is not RelationTargetType.EVENT
        ):
            return False
        settled = session.events.get_event(event_item.target_id)
        if not _native_event_matches(
            event=settled,
            job_id=record.job_id,
            authorization_digest=record.authorization_digest,
            step=step,
            phase="settled",
            expected_history_payload=expected_history_payload,
        ):
            return False
        return event_item.revision == str(settled.sequence)
    except Exception:
        return False


def _failure_matches_native_check(failure, action: RecoveryAction) -> MemoryNativeVectorStep:
    step = DIAGNOSTIC_CODE_TO_NATIVE_STEP.get(failure.diagnostic_code)
    if (
        step is None
        or failure.operation != MEMORY_REVECTORIZATION_OPERATION
        or failure.problem_key != memory_revectorization_problem_key(action.target_id)
        or failure.scope_id != action.target_id
        or action.action_id != MEMORY_NATIVE_CHECK_ACTION_ID
    ):
        raise OperationalStatusUnavailable("Memory native verification target changed.")
    return step


def _receipt_to_resolution_evidence(
    *,
    storage_provider: ConversationStorageProvider,
    expected_history,
    failure,
    action: RecoveryAction,
    receipt: MemoryNativeVectorStepReceipt,
) -> tuple[FailureEvidence, ...]:
    with storage_provider.session(readonly=True) as session, session.read_snapshot():
        if expected_history is not None:
            session.history.require_current(expected_history)
        settled = session.events.get_event(receipt.completion_event_id)
        record = session.memory_authorizations.get(action.target_id)
        if settled is None or record is None:
            raise OperationalStatusUnavailable("Memory native settlement receipt is unavailable.")
        evidence = _native_step_evidence(record=record, event=settled)
        history_payload = None if expected_history is None else expected_history.to_payload()
        if not memory_native_step_resolution_is_current(
            action,
            evidence,
            failure=failure,
            session=session,
            expected_history_payload=history_payload,
        ):
            raise OperationalStatusUnavailable("Memory native settlement target changed.")
        return evidence


def _run_memory_native_step_check(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider,
    expected_history,
    native_vector_layouts: MemoryNativeVectorLayoutProvisioner | None,
    failure,
    action: RecoveryAction,
) -> tuple[str, bool, tuple[FailureEvidence, ...], bool]:
    """Verify one existing recorded DDL step and report whether scope custody was acquired."""
    step = _failure_matches_native_check(failure, action)
    if native_vector_layouts is None:
        return "failed", False, failure.evidence, False
    try:
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            if expected_history is not None:
                session.history.require_current(expected_history)
            record, _request, _phase = _require_native_step_target(
                action, session=session, expected_step=step
            )
    except Exception:
        return "failed", False, failure.evidence, False

    try:
        fence = try_acquire_memory_active_generation_shared_scope_fence(
            app_home=resolve_home(app_home),
            provider_plugin_id=record.provider_plugin_id,
            memory_scope_id=record.memory_scope_id,
        )
    except Exception:
        return "failed", False, failure.evidence, False
    if fence is None:
        # A busy scope lock can belong to a worker, writer, or migration.
        return "inconclusive", False, failure.evidence, False

    try:
        try:
            with storage_provider.session(readonly=True) as session, session.read_snapshot():
                if expected_history is not None:
                    session.history.require_current(expected_history)
                _record, request, _phase = _require_native_step_target(
                    action, session=session, expected_step=step
                )
        except Exception:
            return "failed", False, failure.evidence, True
        try:
            receipt = native_vector_layouts.reconcile_rebuild_step(request, step=step)
        except MemoryNativeVectorPreconditionUnavailable:
            return "failed", False, failure.evidence, True
        except MemoryNativeVectorReadinessUnavailable:
            return "inconclusive", False, failure.evidence, True
        except MemoryNativeVectorOutcomeUnknown as error:
            if error.reason == "catalog_read_error":
                return "failed", False, failure.evidence, True
            return "inconclusive", False, failure.evidence, True
        except TransactionOutcomeUnknownError:
            raise
        except Exception:
            return "failed", False, failure.evidence, True
    finally:
        with suppress(BaseException):
            fence.release()

    if (
        type(receipt) is not MemoryNativeVectorStepReceipt
        or receipt.job_id != action.target_id
        or receipt.step != step
    ):
        return "failed", False, failure.evidence, True
    try:
        evidence = _receipt_to_resolution_evidence(
            storage_provider=storage_provider,
            expected_history=expected_history,
            failure=failure,
            action=action,
            receipt=receipt,
        )
    except Exception:
        return "failed", False, failure.evidence, True
    return "succeeded", True, evidence, True


def execute_memory_native_step_check(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider,
    expected_history,
    native_vector_layouts: MemoryNativeVectorLayoutProvisioner | None,
    failure,
    action: RecoveryAction,
) -> tuple[str, bool, tuple[FailureEvidence, ...]]:
    """Verify one existing recorded DDL step with zero DDL and zero embedding calls."""
    status, resolved, evidence, _custody = _run_memory_native_step_check(
        app_home=app_home,
        storage_provider=storage_provider,
        expected_history=expected_history,
        native_vector_layouts=native_vector_layouts,
        failure=failure,
        action=action,
    )
    return status, resolved, evidence


def inspect_memory_native_step_recovery(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider,
    expected_history,
    native_vector_layouts: MemoryNativeVectorLayoutProvisioner | None,
    failure,
    action: RecoveryAction,
    request_status: str,
) -> tuple[str, bool, tuple[FailureEvidence, ...]]:
    """Inspect a previously claimed verification using Memory custody and exact receipts."""
    _failure_matches_native_check(failure, action)
    with storage_provider.session(readonly=True) as session, session.read_snapshot():
        if expected_history is not None:
            session.history.require_current(expected_history)
        job = session.runtime.get_job(action.target_id)
        record = session.memory_authorizations.get(action.target_id)
        terminal = _terminal_evidence(job=job, record=record)
        if terminal is not None:
            return ("terminal", False, terminal)
    if native_vector_layouts is None:
        return ("unchanged", False, failure.evidence)
    status, resolved, evidence, custody_acquired = _run_memory_native_step_check(
        app_home=app_home,
        storage_provider=storage_provider,
        expected_history=expected_history,
        native_vector_layouts=native_vector_layouts,
        failure=failure,
        action=action,
    )
    if resolved:
        return ("succeeded", True, evidence)
    if request_status == "pending" and custody_acquired and status in ("inconclusive", "failed"):
        # Acquired Memory custody proved no active verifier holds this step.
        return (status, False, failure.evidence)
    return ("unchanged", False, failure.evidence)


def _has_active_failure_readonly(
    *,
    storage_provider: ConversationStorageProvider,
    problem_key: str,
    expected_history=None,
) -> bool:
    with storage_provider.session(readonly=True) as session, session.read_snapshot():
        session.history.require_current(
            session.admitted_history if expected_history is None else expected_history
        )
        session.operational_failures.require_ready()
        return session.operational_failures.get_active(problem_key) is not None


def _has_any_revectorization_active_failure_readonly(
    *,
    storage_provider: ConversationStorageProvider,
    expected_history=None,
) -> bool:
    with storage_provider.session(readonly=True) as session, session.read_snapshot():
        session.history.require_current(
            session.admitted_history if expected_history is None else expected_history
        )
        store = session.operational_failures
        store.require_ready()
        after = ""
        while True:
            page = store.list_active(limit=_RECONCILIATION_PAGE_SIZE, after=after)
            for failure in page:
                if (
                    failure.operation == MEMORY_REVECTORIZATION_OPERATION
                    and failure.problem_key == memory_revectorization_problem_key(failure.scope_id)
                ):
                    return True
            if len(page) < _RECONCILIATION_PAGE_SIZE:
                return False
            after = page[-1].failure_id


def resolve_memory_revectorization_failure_if_terminal(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider,
    job_id: str,
    expected_history=None,
):
    """Resolve one active rebuild failure only from confirmed terminal owner evidence."""
    problem_key = memory_revectorization_problem_key(job_id)
    try:
        if not _has_active_failure_readonly(
            storage_provider=storage_provider,
            problem_key=problem_key,
            expected_history=expected_history,
        ):
            return None
        with storage_provider.session() as session:
            service, transactions, store = service_for_session(
                session, expected_history=expected_history
            )
            with transactions.transaction() as scope:
                active = store.get_active(problem_key)
                if active is None:
                    return None
                job = session.runtime.get_job(job_id)
                record = session.memory_authorizations.get(job_id)
                terminal = _terminal_evidence(job=job, record=record)
                if terminal is None:
                    return None
                return _resolve_active_with_terminal(
                    service=service,
                    active=active,
                    terminal=terminal,
                    scope=scope,
                    app_home=app_home,
                    record=record,
                )
    except OperationalFailureConflict:
        return None
    except Exception as error:
        report_publication_failure(app_home, error, stage="resolution")
        return None


def reconcile_existing_memory_revectorization_failures(
    *,
    storage_provider: ConversationStorageProvider,
    expected_history=None,
    app_home: Path | None = None,
) -> None:
    """Resolve stale active Memory rebuild failures whose durable Job is already terminal."""
    if not _has_any_revectorization_active_failure_readonly(
        storage_provider=storage_provider,
        expected_history=expected_history,
    ):
        return
    with storage_provider.session() as session:
        service, transactions, store = service_for_session(
            session, expected_history=expected_history
        )
        after = ""
        while True:
            with transactions.transaction() as scope:
                store.require_ready()
                page = store.list_active(limit=_RECONCILIATION_PAGE_SIZE, after=after)
                for failure in page:
                    if (
                        failure.operation != MEMORY_REVECTORIZATION_OPERATION
                        or failure.problem_key
                        != memory_revectorization_problem_key(failure.scope_id)
                    ):
                        continue
                    job = session.runtime.get_job(failure.scope_id)
                    record = session.memory_authorizations.get(failure.scope_id)
                    terminal = _terminal_evidence(job=job, record=record)
                    if terminal is None:
                        continue
                    with suppress(OperationalFailureConflict):
                        _resolve_active_with_terminal(
                            service=service,
                            active=failure,
                            terminal=terminal,
                            scope=scope,
                            app_home=app_home,
                            record=record,
                        )
            if len(page) < _RECONCILIATION_PAGE_SIZE:
                break
            after = page[-1].failure_id
