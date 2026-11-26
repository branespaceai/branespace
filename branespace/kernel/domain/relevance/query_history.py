"""Canonical query custody facts; no relevance content, ranking or effect authority."""

from collections.abc import Mapping
from dataclasses import asdict, fields, replace

from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationRecord,
    RelevanceQueryOperationValidationError,
    _uuid,
)
from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationState as State,
)
from branespace.kernel.domain.substrate.events import Event

QUERY_OPERATION_SOURCE = "kernel.relevance.query"
QUERY_OPERATION_EVENT = "kernel.relevance.query_operation.recorded"
QUERY_OPERATION_BRANE = "kernel.relevance.query_operation.v1"
_RECORD_FIELDS = {field.name for field in fields(RelevanceQueryOperationRecord)}


def query_identity_matches(expected, current) -> bool:
    """Retained audit custody survives state changes, never coordinate changes."""
    return current is not None and all(
        getattr(expected, field) == getattr(current, field)
        for field in (
            "operation_id",
            "operation_nonce",
            "operation_kind",
            "runtime_generation",
            "route_key_digest",
            "operation_route_digest",
            "source_plugin_id",
            "provider_plugin_id",
            "authority_id",
            "caller_plugin_id",
            "purpose_id",
            "focus_digest",
            "focus_session_id",
            "created_at",
        )
    )


def query_fact_payload(record: RelevanceQueryOperationRecord, previous_event_id: str | None):
    return {
        "schema_version": 1,
        "operation_id": record.operation_id,
        "previous_event_id": previous_event_id,
        "record": asdict(record),
    }


def query_record_from_event(event: Event) -> RelevanceQueryOperationRecord:
    payload = event.payload
    if (
        event.source != QUERY_OPERATION_SOURCE
        or event.event_type != QUERY_OPERATION_EVENT
        or set(payload) != {"schema_version", "operation_id", "previous_event_id", "record"}
        or type(payload["schema_version"]) is not int
        or payload["schema_version"] != 1
        or not isinstance(payload["record"], Mapping)
        or set(payload["record"]) != _RECORD_FIELDS
    ):
        invalid_query_history()
    if payload["previous_event_id"] is not None:
        _uuid("previous_event_id", payload["previous_event_id"])
    record = RelevanceQueryOperationRecord(**payload["record"])
    if record.operation_id != payload["operation_id"] or event.actor_id != record.caller_plugin_id:
        invalid_query_history()
    return record


def require_query_transition(previous, current: RelevanceQueryOperationRecord) -> None:
    if previous is None:
        if (
            current.state is not State.PREPARED
            or current.authority_scope_digest is not None
            or current.created_at != current.updated_at
        ):
            invalid_query_history()
        return
    if previous.is_terminal:
        invalid_query_history()
    changes = {"updated_at": current.updated_at}
    if previous.state is State.PREPARED and current.state is State.PREPARED:
        if current.authority_scope_digest is None or previous.authority_scope_digest not in (
            None,
            current.authority_scope_digest,
        ):
            invalid_query_history()
        changes["authority_scope_digest"] = current.authority_scope_digest
    elif previous.state is State.PREPARED and current.state is State.IN_FLIGHT:
        if (
            previous.authority_scope_digest is None
            or current.nonce_consumed_at != current.updated_at
        ):
            invalid_query_history()
        changes.update(state=current.state, nonce_consumed_at=current.nonce_consumed_at)
    elif (
        previous.state is State.PREPARED
        and current.state is State.FAILED
        or previous.state is State.IN_FLIGHT
        and current.state in {State.SUCCEEDED, State.RESPONSE_REJECTED, State.OUTCOME_UNKNOWN}
    ):
        if current.terminal_at != current.updated_at:
            invalid_query_history()
        changes.update(
            state=current.state,
            terminal_at=current.terminal_at,
            failure_code=current.failure_code,
            availability_proven=current.availability_proven,
        )
    else:
        invalid_query_history()
    if replace(previous, **changes) != current:
        invalid_query_history()


def invalid_query_history():
    raise RelevanceQueryOperationValidationError(
        "Query-operation canonical history is inconsistent."
    )
