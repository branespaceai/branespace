"""Archive and ownership checks for native conversation deletion projections."""

from branespace.kernel.domain.agents.sessions.deletion import (
    ConversationDeletionError as AgentSessionDeletionProjectionError,
)
from branespace.kernel.domain.governance.identity import PrincipalScope


def require_archived_session(session, archive):
    if (
        archive is None
        or archive.source != "kernel.conversation.runtime"
        or archive.event_type != "kernel.conversation.session.archived"
        or archive.payload.get("archived") is not True
    ):
        raise AgentSessionDeletionProjectionError("Canonical archive authority is unavailable.")
    if not bool(session["archived"]):
        raise AgentSessionDeletionProjectionError(
            "agent session must be archived before permanent deletion."
        )


def deletion_turn_inventory(turns):
    if any(row["state"] in {"queued", "running", "cancellation_requested"} for row in turns):
        raise AgentSessionDeletionProjectionError(
            "agent session has an active turn and cannot be permanently deleted."
        )

    turn_ids = tuple(row["turn_id"] for row in turns)
    message_ids = tuple(
        message_id
        for row in turns
        for message_id in (row["submitted_message_id"], row["output_message_id"])
        if message_id is not None
    )
    content_object_ids = tuple(
        dict.fromkeys(
            object_id
            for row in turns
            for object_id in (
                row["submitted_content_object_id"],
                row["output_content_object_id"],
            )
            if object_id is not None
        )
    )
    return turn_ids, message_ids, content_object_ids


def checked_intake_actors(inputs, conversation_id, events, *, scope):
    actors = {}
    for event in events:
        if event.event_type != "kernel.conversation_inputs.updated":
            continue
        input_id = event.payload.get("input_id")
        capture = inputs.get_capture(conversation_id, input_id, scope=scope)
        if capture is not None:
            fact = inputs.get(conversation_id, input_id, scope=scope)
            if fact is None or fact.event_id != event.id:
                raise AgentSessionDeletionProjectionError("Queue deletion facts differ.")
            actors[input_id] = capture.authority_scope.principal_scope.principal_id
    return actors


def pending_content_actors(inputs, conversation_id, rows, *, scope):
    actors = {}
    for row in rows:
        capture = inputs.get_capture(conversation_id, row["input_id"], scope=scope)
        if capture is not None:
            actors[row["input_id"]] = capture.authority_scope.principal_scope.principal_id
    return actors


def require_cleanup_limit(limit):
    if type(limit) is not int or not 1 <= limit <= 100:
        raise AgentSessionDeletionProjectionError("Content cleanup limit is invalid.")


def cleanup_authorities(store, rows):
    # Canonical ownership/deletion proof precedes candidate object identities.
    return tuple(
        store.get_owned(
            row["conversation_id"], PrincipalScope(row["principal_id"], row["private_space_id"])
        )
        for row in rows
    )
