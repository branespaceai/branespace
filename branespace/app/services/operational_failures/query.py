"""Observe relevance queries after their durable owner settles the invocation."""

from dataclasses import replace
from pathlib import Path

from branespace.data_layer.sqlite.relevance.queries.store import SQLiteRelevanceQueryOperationStore
from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationKind,
    RelevanceQueryOperationRecord,
    RelevanceQueryOperationState,
)
from branespace.kernel.domain.substrate.operational_failures import (
    FailureEvidence,
    FailureObservation,
)

from .fallback import _observe


def report_query_settlement(
    home: Path, record: RelevanceQueryOperationRecord, provider_plugin_id: str
) -> None:
    """A late worker exception cannot replace the owner's uncertain outcome.

    Each dispatched uncertain query remains independent. A new successful query
    does not settle its predecessor, and this observer never retries execution.
    Pre-dispatch unavailability stays in the query's existing response projection.
    """
    if (
        record.operation_kind is not RelevanceQueryOperationKind.QUERY
        or record.state is not RelevanceQueryOperationState.OUTCOME_UNKNOWN
    ):
        return
    _observe(
        home,
        FailureObservation(
            problem_key=f"relevance-query:{record.operation_id}",
            plugin_id=provider_plugin_id,
            operation="relevance.query",
            scope_id=record.route_key_digest,
            diagnostic_code="outcome_unconfirmed",
            evidence=(FailureEvidence("object", f"capability-invocation:{record.operation_id}"),),
            outcome="outcome_unknown",
        ),
    )


def reconcile_existing_query_failures(home: Path) -> None:
    """Correct old generic labels from exact owner evidence, without resolving them."""
    from .commands import operational_connection, service_for_connection

    with operational_connection(home) as connection:
        service, transactions, store = service_for_connection(connection)
        queries = SQLiteRelevanceQueryOperationStore(connection)
        after = ""
        while True:
            with transactions.transaction() as scope:
                page = store.list_active(limit=100, after=after)
                for failure in page:
                    if (
                        failure.operation != "relevance.query"
                        or failure.outcome == "outcome_unknown"
                    ):
                        continue
                    evidence = failure.evidence
                    if len(evidence) != 1 or evidence[0].target_type.value != "object":
                        continue
                    prefix = "capability-invocation:"
                    if not evidence[0].target_id.startswith(prefix):
                        continue
                    record = queries.get(evidence[0].target_id[len(prefix) :])
                    if (
                        record is not None
                        and record.operation_kind is RelevanceQueryOperationKind.QUERY
                        and record.state is RelevanceQueryOperationState.OUTCOME_UNKNOWN
                    ):
                        service.observe_failure(
                            replace(
                                failure.observation,
                                outcome="outcome_unknown",
                                diagnostic_code="outcome_unconfirmed",
                                evidence=failure.evidence
                                + (
                                    FailureEvidence(
                                        "object",
                                        f"relevance-query:{record.operation_id}",
                                        record.terminal_at,
                                    ),
                                ),
                                actions=(),
                            ),
                            scope=scope,
                        )
            if len(page) < 100:
                break
            after = page[-1].failure_id
