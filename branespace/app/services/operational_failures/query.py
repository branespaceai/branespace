"""Observe relevance queries after their durable owner settles the invocation."""

import hashlib
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path

from branespace.data_layer.sqlite.operational_failures.store import SQLiteOperationalFailureStore
from branespace.data_layer.sqlite.relevance.queries.store import SQLiteRelevanceQueryOperationStore
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.relevance_declarations import RelevanceRouteKind
from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationKind,
    RelevanceQueryOperationRecord,
    RelevanceQueryOperationState,
)
from branespace.kernel.domain.substrate.operational_failures import (
    FailureEvidence,
    FailureObservation,
    OperationalFailure,
    OperationalFailureConflict,
)

from .commands import operational_connection


@dataclass(frozen=True, slots=True)
class QueryAvailabilityCapture:
    operation_id: str
    failures: tuple[OperationalFailure, ...]
    host_local_read_only: bool = False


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


def capture_query_failure(
    home: Path, record: RelevanceQueryOperationRecord, *, route=None
) -> QueryAvailabilityCapture | None:
    """Capture before dispatch; this is inspection, never query or model execution."""
    key = query_availability_key(record)
    if key is None:
        return None
    host_local_read_only = (
        route is not None
        and route.provider.route_kind is RelevanceRouteKind.HOST_LOCAL_PROJECTION
        and route.provider.connection_type_id is None
        and route.provider.provider_plugin_id == record.provider_plugin_id
        and route.operation_route_digest == record.operation_route_digest
        and record.operation_kind is RelevanceQueryOperationKind.QUERY
    )
    try:
        with operational_connection(home, readonly=True) as connection:
            store = SQLiteOperationalFailureStore(connection)
            known = store.get_active(key)
            failures = () if known is None else (known,)
            if host_local_read_only and record.provider_plugin_id is not None:
                queries = SQLiteRelevanceQueryOperationStore(connection)
                failures += tuple(
                    failure
                    for failure in store.list_active_for_scope(
                        operation="relevance.query",
                        scope_id=key,
                        plugin_id=record.provider_plugin_id,
                    )
                    if _same_uncertain_query_scope(failure, record, queries)
                )
            return (
                QueryAvailabilityCapture(record.operation_id, failures, host_local_read_only)
                if failures
                else None
            )
    except Exception:
        # Missing capture is not recovery proof and loses no new failure report.
        return None


def _same_uncertain_query_scope(failure, record, queries) -> bool:
    evidence = failure.evidence
    prefix = "capability-invocation:"
    if (
        failure.outcome != "outcome_unknown"
        or len(evidence) != 1
        or evidence[0].target_type.value != "object"
        or not evidence[0].target_id.startswith(prefix)
    ):
        return False
    prior = queries.get(evidence[0].target_id[len(prefix) :])
    return (
        prior is not None
        and prior.operation_id != record.operation_id
        and prior.operation_kind is RelevanceQueryOperationKind.QUERY
        and prior.state is RelevanceQueryOperationState.OUTCOME_UNKNOWN
        and failure.problem_key == f"relevance-query:{prior.operation_id}"
        and all(
            getattr(prior, field) == getattr(record, field)
            for field in (
                "route_key_digest",
                "provider_plugin_id",
                "focus_session_id",
                "authority_scope_digest",
                "source_plugin_id",
                "authority_id",
                "caller_plugin_id",
                "purpose_id",
            )
        )
    )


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
            and type(captured) is QueryAvailabilityCapture
            and captured.operation_id == record.operation_id
        ):
            for failure in captured.failures:
                if (
                    failure.scope_id != key
                    or failure.plugin_id != provider_plugin_id
                    or failure.operation != "relevance.query"
                    or (failure.outcome == "outcome_unknown" and not captured.host_local_read_only)
                ):
                    continue
                with suppress(OperationalFailureConflict):
                    service.resolve_failure(
                        failure_id=failure.failure_id,
                        expected_revision=failure.revision,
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
