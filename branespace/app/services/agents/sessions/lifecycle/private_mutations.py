"""Owned metadata commands inside the caller's authority and namespace permit."""

from collections.abc import Callable
from datetime import datetime

from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionConflict,
    AgentSessionNotFound,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    AGENT_SESSION_ARCHIVE_COMMAND,
    AGENT_SESSION_METADATA_PROFILE_NAMESPACE,
    AGENT_SESSION_RENAME_COMMAND,
    AGENT_SESSION_RESTORE_COMMAND,
    _duplicate_invocation_id,
    _idempotency_timestamps,
    _timestamp_milliseconds,
)
from branespace.app.services.agents.sessions.lifecycle.private_storage import (
    get_private_conversation_in_transaction,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_ARCHIVED_EVENT_TYPE,
    AGENT_SESSION_RENAMED_EVENT_TYPE,
    AGENT_SESSION_RESTORED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionRecord,
    turn_event_payload,
    validate_session_title,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    command_idempotency_request_digest,
)
from branespace.kernel.domain.governance.commands import CommandDescriptor, CommandRequest
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageSession
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.services.commands import CommandPolicy

_EVENTS = {
    AGENT_SESSION_RENAME_COMMAND: AGENT_SESSION_RENAMED_EVENT_TYPE,
    AGENT_SESSION_ARCHIVE_COMMAND: AGENT_SESSION_ARCHIVED_EVENT_TYPE,
    AGENT_SESSION_RESTORE_COMMAND: AGENT_SESSION_RESTORED_EVENT_TYPE,
}
_POLICY = CommandPolicy(
    descriptors=tuple(
        CommandDescriptor(command, ("local.cli", "local.http", "managed.http"))
        for command in _EVENTS
    )
)


def mutate_owned_conversation_in_transaction(
    *,
    session: ConversationStorageSession,
    transaction_scope: TransactionScope,
    principal_scope: PrincipalScope,
    clock: Callable[[], datetime],
    conversation_id: str,
    title: str | None,
    archived: bool | None,
    command_name: str,
    event_type: str,
    authority_scope: str,
    idempotency_key: str,
    actor_id: str | None,
    origin: str,
) -> tuple[AgentSessionRecord, bool]:
    """Authentication and live membership remain with the composing caller.

    Ownership precedes even duplicate-receipt reads. A receipt never supplies
    authority or chooses which conversation may be returned.
    """
    _POLICY.require_allowed(CommandRequest(command_name, origin, actor_id=actor_id))
    if event_type != _EVENTS[command_name]:
        raise AgentSessionConflict("Session metadata command is invalid.")
    if command_name == AGENT_SESSION_RENAME_COMMAND:
        title = validate_session_title(title)
        if archived is not None:
            raise AgentSessionConflict("Session rename cannot change archive state.")
    elif title is not None or archived is not (command_name == AGENT_SESSION_ARCHIVE_COMMAND):
        raise AgentSessionConflict("Session archive command is invalid.")
    current = get_private_conversation_in_transaction(
        session=session,
        transaction_scope=transaction_scope,
        principal_scope=principal_scope,
        conversation_id=conversation_id,
    )
    if current is None:
        raise AgentSessionNotFound("agent session was not found.")
    now_value = clock()
    now, expires_at = _idempotency_timestamps(now_value)
    receipt_scope = CommandIdempotencyScope(
        command_name=command_name,
        command_origin=origin,
        authority_scope=(
            f"{authority_scope}|principal={principal_scope.principal_id}"
            f"|space={principal_scope.private_space_id}"
        ),
        profile_namespace=AGENT_SESSION_METADATA_PROFILE_NAMESPACE,
    )
    digest = command_idempotency_request_digest(
        scope=receipt_scope,
        payload={"session_id": conversation_id, "title": title, "archived": archived},
    )
    reservation = session.idempotency.reserve(
        scope=receipt_scope,
        idempotency_key=idempotency_key,
        request_digest=digest,
        selected_provider_id=None,
        invocation_id=None,
        now=now,
        expires_at=expires_at,
    )
    duplicate_id = _duplicate_invocation_id(reservation)
    if duplicate_id is not None:
        if duplicate_id != conversation_id:
            raise AgentSessionUnavailable("Session metadata receipt is inconsistent.")
        _require_trace(
            session,
            current,
            reservation.record.trace_event_id,
            reservation.record.trace_event_sequence,
        )
        return current, True
    if reservation.state is CommandIdempotencyReservationState.CONFLICT:
        raise AgentSessionConflict("Idempotency key was reused for another metadata command.")
    if reservation.state is not CommandIdempotencyReservationState.RESERVED:
        raise AgentSessionUnavailable("Session metadata receipt is unavailable.")
    next_title = current.title_override if title is None else title
    next_archived = current.archived if archived is None else archived
    if (next_title, next_archived) == (current.title_override, current.archived):
        updated = current
    else:
        payload = {
            "session_id": conversation_id,
            "previous_revision": current.session_revision,
            "command_origin": origin,
        }
        if title is not None:
            payload["title"] = title
        if archived is not None:
            payload["archived"] = archived
        event = session.events.append_in_current_transaction(
            scope=transaction_scope,
            event_type=event_type,
            actor_id=actor_id,
            source=AGENT_SESSION_TURN_EVENT_SOURCE,
            payload=turn_event_payload(payload),
        )
        updated = session.conversations.update_session_metadata(
            conversation_id=conversation_id,
            expected_revision=current.session_revision,
            title_override=next_title,
            archived=next_archived,
            event_id=event.id,
            event_sequence=event.sequence,
            timestamp=_timestamp_milliseconds(now_value),
        )
    session.idempotency.complete(
        expected_reservation=reservation.record,
        scope=receipt_scope,
        idempotency_key=idempotency_key,
        selected_provider_id=None,
        invocation_id=conversation_id,
        trace_event_id=updated.metadata_event_id,
        trace_event_sequence=updated.metadata_event_sequence,
        now=now,
    )
    return updated, False


def _require_trace(session, current, event_id, sequence):
    event = None if event_id is None else session.events.get_event(event_id)
    if (
        event is None
        or type(sequence) is not int
        or event.sequence != sequence
        or current.metadata_event_sequence is None
        or sequence > current.metadata_event_sequence
    ):
        raise AgentSessionUnavailable("Session metadata receipt provenance is inconsistent.")

    if event.id == current.source_event_id:
        # Resource ownership validation already checked this exact creation fact.
        return
    if (
        event.event_type not in _EVENTS.values()
        or event.source != AGENT_SESSION_TURN_EVENT_SOURCE
        or event.payload.get("session_id") != current.conversation_id
    ):
        raise AgentSessionUnavailable("Session metadata receipt provenance is inconsistent.")
