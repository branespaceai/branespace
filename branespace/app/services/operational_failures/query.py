"""Observe relevance queries after their durable owner settles the invocation."""

import hashlib
from contextlib import suppress
from dataclasses import dataclass, replace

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
    record: RelevanceQueryOperationRecord,
    *,
    route=None,
    storage_provider,
    expected_history=None,
) -> QueryAvailabilityCapture | None:
    """Capture before dispatch; this is inspection, never query or model execution."""
    from .storage import operational_storage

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
        with (
            operational_storage(
                provider=storage_provider, readonly=True, expected_history=expected_history
            ) as owner,
            owner.snapshot(),
        ):
            store = owner.store
            known = store.get_active(key)
            failures = () if known is None else (known,)
            if host_local_read_only and record.provider_plugin_id is not None:
                failures += tuple(
                    failure
                    for failure in store.list_active_for_scope(
                        operation="relevance.query",
                        scope_id=key,
                        plugin_id=record.provider_plugin_id,
                    )
                    if _same_uncertain_query_scope(failure, record, owner.queries)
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
    if not unknown and record.failure_code == "relevance.invocation.focus_archived":
        return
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


def reconcile_existing_query_failures(*, storage_provider, expected_history=None) -> None:
    """Reconcile query availability against retained owner evidence at startup."""
    from .archived_queries import archived_query_evidence
    from .storage import operational_storage

    with operational_storage(provider=storage_provider, expected_history=expected_history) as owner:
        service, transactions, store = owner.service, owner.transactions, owner.store
        after = ""
        while True:
            with transactions.transaction() as scope:
                page = store.list_active(limit=100, after=after)
                for failure in page:
                    if failure.operation != "relevance.query":
                        continue
                    evidence = failure.evidence
                    if len(evidence) != 1 or evidence[0].target_type.value != "object":
                        continue
                    prefix = "capability-invocation:"
                    if not evidence[0].target_id.startswith(prefix):
                        continue
                    record = owner.queries.get(evidence[0].target_id[len(prefix) :])
                    if (
                        record is None
                        or record.operation_kind is not RelevanceQueryOperationKind.QUERY
                        or record.state is not RelevanceQueryOperationState.OUTCOME_UNKNOWN
                    ):
                        continue
                    if failure.outcome == "outcome_unknown":
                        if (
                            failure.scope_id != query_availability_key(record)
                            or failure.plugin_id != record.provider_plugin_id
                            or failure.problem_key != f"relevance-query:{record.operation_id}"
                            or failure.observation.diagnostic_code != "outcome_unconfirmed"
                        ):
                            continue
                        try:
                            archive = archived_query_evidence(owner, record, scope=scope)
                        except ValueError:
                            continue
                        if archive:
                            with suppress(OperationalFailureConflict):
                                service.resolve_failure(
                                    failure_id=failure.failure_id,
                                    expected_revision=failure.revision,
                                    evidence=archive,
                                    scope=scope,
                                )
                        continue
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
