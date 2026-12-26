"""Archive and ownership checks for native conversation deletion projections."""

from branespace.kernel.domain.agents.sessions.deletion import (
    ConversationDeletionError as AgentSessionDeletionProjectionError,
)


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
