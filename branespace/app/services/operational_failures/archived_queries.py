"""Owner evidence for retiring the availability of an archived conversation."""

from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_ARCHIVED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
)
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrantStatus
from branespace.kernel.domain.models import model_embedding_invocations as embedding
from branespace.kernel.domain.relevance.query_history import (
    QUERY_OPERATION_EVENT,
    query_record_from_event,
)
from branespace.kernel.domain.relevance.query_operations import RelevanceQueryOperationState
from branespace.kernel.domain.relevance.query_v1 import (
    RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
    RELEVANCE_QUERY_CAPABILITY_NAME,
    RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
    RelevanceQueryAuthorityScope,
)
from branespace.kernel.domain.substrate.operational_failures import FailureEvidence
from branespace.kernel.ports.substrate.events import EventReadWindow

_TEXT_EVENTS = (
    embedding.MODEL_EMBEDDING_STARTED_EVENT_TYPE,
    embedding.MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
    embedding.MODEL_EMBEDDING_FAILED_EVENT_TYPE,
    embedding.MODEL_EMBEDDING_RESPONSE_INVALID_EVENT_TYPE,
)
_CHILD_EVENTS = _TEXT_EVENTS + tuple(
    name.replace(".embedding.", ".embedding.multimodal.") for name in _TEXT_EVENTS
)


def archived_query_evidence(owner, record, *, scope):
    if record.failure_code != "relevance.invocation.provider_failed" or not record.focus_session_id:
        return ()
    source = owner.relevance_storage(scope=scope).source
    conversation = source.conversations.get_private_session(
        record.focus_session_id, source.principal
    )
    if conversation is None or not conversation.archived or not conversation.metadata_event_id:
        return ()
    archive = source.events.get_event(conversation.metadata_event_id)
    if (
        archive is None
        or archive.event_type != AGENT_SESSION_ARCHIVED_EVENT_TYPE
        or archive.source != AGENT_SESSION_TURN_EVENT_SOURCE
        or archive.sequence != conversation.metadata_event_sequence
        or archive.payload.get("session_id") != record.focus_session_id
        or archive.payload.get("archived") is not True
    ):
        return ()
    (history,) = source.events.read_event_windows(
        (EventReadWindow((QUERY_OPERATION_EVENT,), 5, operation_id=record.operation_id),)
    )
    if len(history) < 2:
        return ()
    entered, terminal = history[-2:]
    if (
        not entered.sequence < archive.sequence < terminal.sequence
        or terminal.payload.get("previous_event_id") != entered.id
        or query_record_from_event(entered).state is not RelevanceQueryOperationState.IN_FLIGHT
        or query_record_from_event(terminal) != record
        or not _local_message_grant(owner.session, record)
    ):
        return ()
    # Legacy embedding events have no parent query ID. Require completion of every
    # possible child during dispatch. A truncated window cannot reach its terminal.
    (interval,) = source.events.read_event_windows(
        (
            EventReadWindow(
                (*_CHILD_EVENTS, QUERY_OPERATION_EVENT), 256, after_sequence=entered.sequence
            ),
        )
    )
    if not _embeddings_completed(interval, terminal.id, record.provider_plugin_id):
        return ()
    return (
        FailureEvidence("event", archive.id, str(archive.sequence)),
        FailureEvidence("event", terminal.id, str(terminal.sequence)),
    )


def _local_message_grant(session, record):
    grant, _ = session.scoped_permissions.get_current_with_event_revision(
        caller_plugin_id=record.caller_plugin_id,
        capability_name=RELEVANCE_QUERY_CAPABILITY_NAME,
        risk_class=RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
        authority_scope_schema_id=RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
        authority_scope_digest=record.authority_scope_digest,
    )
    if grant is None or grant.status is not ScopedPermissionGrantStatus.ACTIVE:
        return False
    authority = RelevanceQueryAuthorityScope.from_payload(grant.authority_scope)
    value = authority.payload
    return (
        authority.digest == record.authority_scope_digest
        and value["caller"]
        == {"plugin_id": record.caller_plugin_id, "purpose_id": record.purpose_id}
        and value["source"]["plugin_id"] == record.source_plugin_id
        and value["authority"]["authority_id"] == record.authority_id
        and value["provider"]["plugin_id"] == record.provider_plugin_id
        and value["route_kind"] == "host_local_projection"
        and value["connection"]["kind"] == "none"
        and value["destination"]["egress_class"] in ("none", "local_process")
        and value["disclosure"].get("material_class") == "conversation.message_references"
    )


def _embeddings_completed(events, terminal_id, provider_id):
    started, completed = {}, set()
    for event in events:
        if event.id == terminal_id:
            return bool(started) and started.keys() == completed
        if event.event_type == QUERY_OPERATION_EVENT:
            continue
        if event.source != embedding.MODEL_EMBEDDING_EVENT_SOURCE:
            return False
        payload = event.payload
        if event.actor_id != payload.get("caller_plugin_id"):
            return False
        if event.actor_id != provider_id:
            continue
        invocation_id = payload.get("invocation_id")
        if event.event_type == embedding.MODEL_EMBEDDING_STARTED_EVENT_TYPE:
            fact = embedding.parse_model_embedding_started_payload(payload)
            if (
                invocation_id in started
                or fact["command_origin"] != "internal.relevance.query"
                or fact["data_egress_class"] not in ("none", "local_process")
            ):
                return False
            started[invocation_id] = fact
        elif event.event_type == embedding.MODEL_EMBEDDING_COMPLETED_EVENT_TYPE:
            fact = embedding.parse_model_embedding_terminal_payload(payload)
            if (
                invocation_id not in started
                or invocation_id in completed
                or fact["terminal_state"] != "completed"
                or any(
                    started[invocation_id][key] != fact[key]
                    for key in started[invocation_id].keys() & fact.keys()
                )
            ):
                return False
            completed.add(invocation_id)
        else:
            return False
    return False
