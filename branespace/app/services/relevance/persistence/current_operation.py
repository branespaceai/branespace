"""Exact current-operation selectors and detached host authority facts."""

from contextlib import nullcontext
from dataclasses import replace
from threading import Lock, get_ident

from branespace.kernel.domain.relevance.host_projection_maintenance_authority import (
    relevance_host_projection_maintenance_grant,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.relevance.projection_current import ProjectionOperationCurrentRequest


def current_operation_request(record, *, recovery=False, retirement=False):
    return ProjectionOperationCurrentRequest(
        record=record,
        mode="abandon_generation" if retirement else "recover_receipt" if recovery else "execute",
        grant=None
        if recovery or retirement
        else relevance_host_projection_maintenance_grant(
            authority_scope_digest=record.authorization.payload[
                "maintenance_authority_scope_digest"
            ],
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
            replace(current.request, material=None) if request.material is None else current.request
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
    *,
    storage_owner,
    request,
    record,
    prepared,
    operation,
    retirement=False,
    selected=None,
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


class _ProjectionNoEntryProof:
    """Single-use live receipt; a restart cannot reconstruct this evidence."""

    def __init__(self, record, history, child):
        from branespace.app.services.models.embedding.bound_types import _EmbeddingNoEntryProof

        if type(child) is not _EmbeddingNoEntryProof or child.history != history:
            raise ValueError("Projection child non-entry proof differs.")
        self.record, self.history, self.child, self.used = record, history, child, False
        self._lock, self._thread = Lock(), get_ident()

    def take(self, record, history):
        with self._lock:
            if (
                self.used
                or get_ident() != self._thread
                or record != self.record
                or history != self.history
            ):
                raise ValueError("Projection non-entry proof is unavailable.")
            self.used = True
        return True


class ProjectionChildNotEntered(Exception):
    """Only the retired host worker raises this exact, content-free handoff."""

    def __init__(self, record, history, child):
        super().__init__("The exact projection child was not entered.")
        self.proof = _ProjectionNoEntryProof(record, history, child)
