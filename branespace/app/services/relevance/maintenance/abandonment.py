"""Explicit retirement of one frozen index; its original outcome stays unknown."""

from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.relevance.projections.abandonments import (
    append_abandonment,
    read_abandonment,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionLifecycleState as Lifecycle,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService

from .worker_protocol import build_relevance_host_projection_worker_request


def retirement_proof(owner, record):
    with owner._database_sessions.readonly() as connection:
        return read_abandonment(connection, record)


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


def abandon_frozen_index(owner, record, *, failure, lookup_only=False):
    """Confirm private retirement before releasing the source for a fresh Job.

    Lost responses use the identical request with a read-only provider database.
    Without an existing receipt, that lookup cannot retire anything or call a model.
    """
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
        database_sessions=owner._database_sessions,
    )
    receipt = owner._worker_invoker.invoke(
        record=record,
        prepared=prepared,
        operation=operation,
        request=request,
        require_exact_target=False,
        retirement_lookup=lookup_only,
    )
    # Revalidate the currently activated retirement implementation before recording
    # its receipt. Canonical retirement and the terminal Job transition are atomic.
    owner._planner.revalidate_recovery(record=record, prepared=prepared, retirement=True)
    with owner._database_sessions.existing() as connection:
        transactions = SQLiteUnitOfWork(connection)
        runtime = RuntimeService(
            runtime=SQLiteRuntimeStore(connection),
            events=SQLiteEventStore(connection),
            transactions=transactions,
        )
        with transactions.transaction() as scope:
            previous = read_abandonment(connection, record)
            if previous is not None:
                return previous
            event = append_abandonment(
                connection,
                transactions=transactions,
                scope=scope,
                record=record,
                failure_id=failure.failure_id,
                failure_revision=failure.revision,
                request_digest=request.digest,
                provider_receipt_digest=receipt.digest,
                provider_runtime_artifact_digest=(
                    prepared.sealed_route.provider.provider_runtime_artifact_digest
                ),
            )
            runtime.transition_job_in_current_transaction(
                scope=scope,
                job_id=record.job_id,
                state=JobState.FAILED,
                actor_id="kernel.operational.operator",
            )
    # The normal maintenance worker discovers the successor, using current grants
    # and new operation identities. No model authority is conferred by retirement.
    return event
