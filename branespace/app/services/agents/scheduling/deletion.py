"""Coordinate approved schedule policy with the existing deletion transaction."""

import json

from branespace.app.services.agents.sessions.contracts.errors import AgentSessionBusy
from branespace.kernel.domain.agents.scheduling.records import (
    SCHEDULE_DEFINITION_CONTENT_SCHEMA_ID,
    ScheduleConflict,
    ScheduledConversationBusy,
    after_conversation_deletion,
)
from branespace.kernel.domain.agents.sessions.deletion import ConversationDeletionError
from branespace.kernel.domain.substrate.objects import ObjectId


def retire_scheduled_conversation(
    session, *, scope, principal_scope, session_id, deletion_event_id
):
    store = session.schedules
    try:
        for task in store.list():
            if task.conversation_id != session_id:
                continue
            if session.ownership.get_owned(task.schedule_id, principal_scope) is None:
                raise ScheduleConflict("Scheduled task belongs to another private scope.")
            definition = store.definition(task.definition_id)
            raw = session.structured_content.read(
                brane_id=task.schedule_id,
                schema_id=SCHEDULE_DEFINITION_CONTENT_SCHEMA_ID,
                object_id=ObjectId(definition["content_object_id"]),
                max_bytes=65_536,
            )
            if raw is None:
                raise ScheduleConflict("Scheduled instructions are unavailable.")
            updated = after_conversation_deletion(
                task,
                conversation_mode=json.loads(raw)["conversation_mode"],
                active_occurrence=bool(store.occurrences(task.schedule_id, active=True)),
            )
            if updated != task:
                store.put(updated, previous=task, scope=scope)
        store.retire_conversation(session_id, deletion_event_id, scope=scope)
    except ScheduledConversationBusy:
        raise AgentSessionBusy(
            "A scheduled run is using this conversation. Wait for it to finish before deleting."
        ) from None
    except ScheduleConflict:
        raise ConversationDeletionError("Scheduled conversation custody is unavailable.") from None
