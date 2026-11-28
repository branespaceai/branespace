"""Owner-validated Operational Status publication and reconciliation for Memory rebuilds."""

from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from branespace.kernel.domain.extensions.runtime import Job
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
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.memory.memory_revectorizations import (
    MemoryRevectorizeJobAuthorizationRecord,
)

from .commands import report_publication_failure, service_for_session

MEMORY_REVECTORIZATION_OPERATION = "memory.revectorize.v1"
_RECONCILIATION_PAGE_SIZE = 100


@dataclass(frozen=True, slots=True)
class MemoryRevectorizationFailureContext:
    """Content-free collection target projected from durable rebuild owner state."""

    job_id: str
    provider_id: str
    plugin_id: str
    scope_id: str


def memory_revectorization_problem_key(job_id: str) -> str:
    return f"memory_revectorization:{job_id}"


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
                            service.resolve_failure(
                                failure_id=active.failure_id,
                                expected_revision=active.revision,
                                evidence=terminal,
                                scope=scope,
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
                terminal = _terminal_evidence(
                    job=session.runtime.get_job(job_id),
                    record=session.memory_authorizations.get(job_id),
                )
                if terminal is None:
                    return None
                return service.resolve_failure(
                    failure_id=active.failure_id,
                    expected_revision=active.revision,
                    evidence=terminal,
                    scope=scope,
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
                    terminal = _terminal_evidence(
                        job=session.runtime.get_job(failure.scope_id),
                        record=session.memory_authorizations.get(failure.scope_id),
                    )
                    if terminal is None:
                        continue
                    with suppress(OperationalFailureConflict):
                        service.resolve_failure(
                            failure_id=failure.failure_id,
                            expected_revision=failure.revision,
                            evidence=terminal,
                            scope=scope,
                        )
            if len(page) < _RECONCILIATION_PAGE_SIZE:
                break
            after = page[-1].failure_id
