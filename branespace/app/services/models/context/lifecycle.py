"""Conversation-scoped context traversal and transactional content deletion."""

from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_COVERAGE_RECORDED,
    CONVERSATION_CONTEXT_OPERATION,
    CONVERSATION_TOOL_SOURCE,
)

from .journal import ContextJournal, _require_owned
from .readback import _require_link


def linked_resources(session, conversation_id, relation_type, role):
    after = 0
    while True:
        page = session.relations.read_adjacency_window(
            anchor_target_type="brane",
            anchor_target_id=conversation_id,
            relation_type=relation_type,
            limit=100,
            after_sequence=after,
        )
        if not page:
            return
        for entry in page:
            if entry.peer_role != role or entry.peer_target_type != "brane":
                raise ContextBudgetError("context relation membership invalid")
            _require_link(
                session,
                relation_type,
                (
                    ("conversation", "brane", conversation_id),
                    (role, "brane", entry.peer_target_id),
                ),
            )
            yield entry.peer_target_id
        cursor = max(entry.source_event_sequence for entry in page)
        if cursor <= after:
            raise ContextBudgetError("context relation cursor did not advance")
        after = cursor


def remove_conversation_context(session, *, scope, principal, conversation_id):
    """Purge bodies in the conversation deletion's transaction; keep audit facts."""
    session.require_participants(scope)
    _require_owned(session, conversation_id, principal, "core.conversation")
    for operation_id in linked_resources(
        session,
        conversation_id,
        CONVERSATION_CONTEXT_OPERATION,
        "operation",
    ):
        journal = ContextJournal(
            storage_provider=None,
            principal=principal,
            conversation_id=conversation_id,
            operation_id=operation_id,
            actor_id=None,
            require_current=lambda: None,
        )
        journal._require_owned(session)
        after, seen = 0, set()
        while True:
            page = session.events.list_events_by_type(
                event_types=(CONTEXT_COVERAGE_RECORDED,),
                operation_id=operation_id,
                after_sequence=after,
                limit=100,
            )
            if not page:
                break
            for event in page:
                identity = event.payload["summary_id"]
                if identity not in seen:
                    _require_owned(session, identity, principal, "core.context.summary")
                    session.structured_content.remove_references(brane_id=identity, scope=scope)
                    seen.add(identity)
            after = page[-1].sequence
    for source_id in linked_resources(
        session,
        conversation_id,
        CONVERSATION_TOOL_SOURCE,
        "source",
    ):
        _require_owned(session, source_id, principal, "core.context.tool_source")
        session.structured_content.remove_references(brane_id=source_id, scope=scope)
