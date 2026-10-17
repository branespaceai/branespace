"""Pure canonical proof for scheduling targets after permanent deletion.

Five selected adapters consume these identity rules. SQL, graph projection and
private-resource admission remain with their respective owners.
"""

from branespace.kernel.domain.agents.sessions.deletion import (
    ConversationDeletion,
    require_deletion_provenance,
)
from branespace.kernel.domain.agents.sessions.session_turns import AGENT_SESSION_TURN_EVENT_SOURCE
from branespace.kernel.domain.governance.identity import ResourceAuthorityError

from .records import ScheduleConflict


def require_conversation_reference(record, *, creation, tombstone, ownership, deletion):
    if (
        creation is None
        or creation.id != record["creation_event_id"]
        or creation.source != "kernel.branes"
        or creation.event_type != "kernel.brane.created"
        or creation.payload
        != {"brane_id": record["conversation_id"], "brane_type": "core.conversation"}
    ):
        raise ScheduleConflict("Scheduled conversation identity is unavailable.")
    if record["deletion_event_id"] is None:
        if record["live_conversation_id"] != record["conversation_id"]:
            raise ScheduleConflict("Scheduled live conversation reference is invalid.")
        return False
    if (
        tombstone is None
        or record["live_conversation_id"] is not None
        or tombstone["conversation_id"] != record["conversation_id"]
        or tombstone["deletion_event_id"] != record["deletion_event_id"]
        or tombstone["conversation_event_id"] != record["creation_event_id"]
    ):
        raise ScheduleConflict("Scheduled deletion reference is invalid.")
    try:
        require_deletion_provenance(
            ConversationDeletion(**dict(tombstone)),
            creation=creation,
            ownership=ownership,
            deletion=deletion,
        )
    except ValueError, ResourceAuthorityError:
        raise ScheduleConflict("Scheduled deletion provenance is unavailable.") from None
    return True


def require_turn_reference(record, conversation, *, accepted, deletion):
    if (
        accepted is None
        or accepted.id != record["accepted_event_id"]
        or accepted.source != AGENT_SESSION_TURN_EVENT_SOURCE
        or accepted.event_type != "kernel.conversation.turn.accepted"
        or accepted.payload.get("turn_id") != record["turn_id"]
        or accepted.payload.get("conversation_id") != record["conversation_id"]
        or record["conversation_id"] != conversation["conversation_id"]
        or record["deletion_event_id"] != conversation["deletion_event_id"]
    ):
        raise ScheduleConflict("Scheduled turn provenance is unavailable.")
    if record["deletion_event_id"] is None:
        if record["live_turn_id"] != record["turn_id"]:
            raise ScheduleConflict("Scheduled live turn reference is invalid.")
    elif (
        record["live_turn_id"] is not None
        or deletion is None
        or deletion.id != record["deletion_event_id"]
        or accepted.sequence >= deletion.sequence
    ):
        raise ScheduleConflict("Scheduled turn deletion provenance is invalid.")
