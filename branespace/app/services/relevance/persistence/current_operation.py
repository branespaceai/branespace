"""Exact current-operation selectors and detached host authority facts."""

from contextlib import nullcontext
from dataclasses import replace

from branespace.kernel.domain.relevance.host_projection_maintenance_authority import (
    relevance_host_projection_maintenance_grant,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.relevance.projection_current import ProjectionOperationCurrentRequest


def current_operation_request(record, *, recovery=False, retirement=False):
    return ProjectionOperationCurrentRequest(
        record=record,
        mode="abandon_generation" if retirement else "recover_receipt" if recovery else "execute",
        grant=None if recovery or retirement else relevance_host_projection_maintenance_grant(
            authority_scope_digest=record.authorization.payload["maintenance_authority_scope_digest"],
        ),
    )


def operation_authority_facts(storage, request):
    current = storage.current_operation
    if current is not None:
        # This consumer uses only operation/Job/grant facts. An enclosing owner
        # may additionally acquire text-source evidence; only the source owner
        # consumes it and checks its complete selector. Never relax an explicit
        # source request, or any original operation authority coordinate.
        observed_request = (
            replace(current.request, material=None) if request.material is None
            else current.request
        )
        if observed_request != request:
            raise CoreStorageUnavailable("Relevance operation facts belong to another request.")
        facts = current.read()
        return facts.durable, facts.frozen, facts.job, facts.abandoned
    # Other existing planning/coordination callers may already own a generic
    # selected snapshot. They acquire the same exact facts through its ports.
    record, store = request.record, storage.projections
    return (
        store.get(record.job_id),
        store.get_outcome_unknown_for_source(
            source_authority_id=record.authorization.payload["source_authority_id"],
            source_corpus_id=record.authorization.payload["source_corpus_id"],
            source_plugin_id=record.authorization.payload["source_plugin_id"],
        ),
        storage.runtime.get_job(record.job_id),
        store.read_abandonment(record) if request.mode == "abandon_generation" else None,
    )


def require_operation_authority_current(
    *, storage_owner, request, record, prepared, operation, retirement=False, selected=None,
):
    """Fence one selected-database effect without reconstructing the full plan."""
    from ..maintenance.authorization import (
        require_projection_operation_current,
        require_relevance_host_projection_maintenance_authorization,
    )
    from ..maintenance.contracts import PreparedRelevanceHostProjectionRecovery

    with (
        storage_owner.read_operation(request) if selected is None else nullcontext(selected)
    ) as storage:
        durable, frozen, job, abandoned = operation_authority_facts(storage, request)
        if not retirement and type(prepared) is not PreparedRelevanceHostProjectionRecovery:
            require_relevance_host_projection_maintenance_authorization(
                authority_scope=prepared.maintenance_authority_scope,
                storage=storage,
            )
    require_projection_operation_current(
        record=record,
        operation=operation,
        durable=durable,
        frozen=frozen,
        job=job,
        abandoned=abandoned,
        retirement=retirement,
        recovery=type(prepared) is PreparedRelevanceHostProjectionRecovery,
    )
    return durable
