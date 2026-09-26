"""Observe relevance queries after their durable owner settles the invocation."""

import hashlib
from contextlib import suppress
from dataclasses import replace
from pathlib import Path

from branespace.data_layer.sqlite.relevance.queries.store import SQLiteRelevanceQueryOperationStore
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationKind,
    RelevanceQueryOperationRecord,
    RelevanceQueryOperationState,
)
from branespace.kernel.domain.substrate.operational_failures import (
    FailureEvidence,
    FailureObservation,
    OperationalFailureConflict,
)

from .commands import read_active_failure


def query_availability_key(record: RelevanceQueryOperationRecord) -> str | None:
    """Exact continuing availability; individual attempts retain their focus digest."""
    if record.focus_session_id is None or record.authority_scope_digest is None:
        return None
    value = {
        "route": record.route_key_digest,
        "conversation": record.focus_session_id,
        "authority_scope": record.authority_scope_digest,
    }
    return "query-availability:" + hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def capture_query_failure(home: Path, record: RelevanceQueryOperationRecord):
    key = query_availability_key(record)
    return None if key is None else read_active_failure(home, key)


def publish_query_settlement(service, record, provider_plugin_id, *, captured=None, scope):
    """Publish owner-proved completion in the same transaction as its receipt."""
    if record.operation_kind is not RelevanceQueryOperationKind.QUERY:
        return
    key = query_availability_key(record)
    evidence = (FailureEvidence("object", f"capability-invocation:{record.operation_id}"),)
    if record.state is RelevanceQueryOperationState.SUCCEEDED:
        if (
            record.availability_proven
            and key is not None
            and captured is not None
            and captured.problem_key == key
            and captured.plugin_id == provider_plugin_id
            and captured.operation == "relevance.query"
            and captured.outcome == "failed"
        ):
            with suppress(OperationalFailureConflict):
                service.resolve_failure(
                    failure_id=captured.failure_id,
                    expected_revision=captured.revision,
                    evidence=evidence,
                    scope=scope,
                )
        return
    if record.state not in {
        RelevanceQueryOperationState.OUTCOME_UNKNOWN,
        RelevanceQueryOperationState.RESPONSE_REJECTED,
    }:
        return
    unknown = record.state is RelevanceQueryOperationState.OUTCOME_UNKNOWN
    service.observe_failure(
        FailureObservation(
            problem_key=(
                f"relevance-query:{record.operation_id}" if unknown or key is None else key
            ),
            plugin_id=provider_plugin_id,
            operation="relevance.query",
            scope_id=key or record.route_key_digest,
            diagnostic_code="outcome_unconfirmed" if unknown else "response_invalid",
            evidence=evidence,
            outcome="outcome_unknown" if unknown else "failed",
        ),
        scope=scope,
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
