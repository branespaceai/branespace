"""Canonical queued-turn graph and projection in the caller-owned transaction."""

from branespace.app.services.agents.conversations.messages.message_graph import (
    record_message_graph_with_links,
    supports_message_graph,
)
from branespace.app.services.agents.sessions.lifecycle.completion_graph import (
    _attachment_event_payload,
    _participant,
)
from branespace.kernel.domain.agents.sessions.session_run_limits import accepted_turn_event_payload
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    CORE_CONVERSATION_HAS_TURN_RELATION_TYPE,
    CORE_CONVERSATION_TURN_BRANE_TYPE,
    CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
    CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE,
    AgentSessionTurnRecord,
    AgentSessionTurnState,
)
from branespace.kernel.domain.substrate.branes import RelationDraft, RelationTargetType


def record_queued_turn(
    *,
    registry,
    content_store,
    transaction_scope,
    events,
    turns,
    session_id,
    selection,
    conversation_authority_selection,
    stored_input,
    execution_profile,
    origin,
    actor_id,
    timestamp,
    normalized_attachments=(),
    attachment_egress_confirmed=False,
    web_presenter_session_id=None,
    run_limits=None,
):
    preceding = ()
    if supports_message_graph(registry, transaction_scope):
        from branespace.kernel.services.branes.service import new_id

        turn_id = new_id()
        preceding = ((turn_id, CORE_CONVERSATION_TURN_BRANE_TYPE),)
    else:
        turn_id = registry.create_brane_in_current_transaction(
            scope=transaction_scope, brane_type=CORE_CONVERSATION_TURN_BRANE_TYPE, actor_id=actor_id,
        ).id
    message, attachment_relation_ids = record_submission_message(
        registry=registry, scope=transaction_scope, conversation_id=session_id,
        turn_id=turn_id, content=stored_input, content_store=content_store,
        actor_id=actor_id, attachments=normalized_attachments, preceding_branes=preceding,
    )
    fields = dict(
        event_type=AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
        actor_id=actor_id,
        source=AGENT_SESSION_TURN_EVENT_SOURCE,
        payload=accepted_turn_event_payload(
            {
                "turn_id": turn_id,
                "conversation_id": session_id,
                "submitted_message_id": message.message_id,
                "submitted_content_object_id": message.content_object_id,
                "execution_profile": execution_profile,
                "preset_id": selection.preset_id,
                "preset_revision": selection.preset_revision,
                "agent_provider_id": selection.agent_provider_id,
                "agent_provider_plugin_id": selection.agent_provider_plugin_id,
                "conversation_authority_agent_provider_id": (
                    conversation_authority_selection.agent_provider_id
                ),
                "conversation_authority_agent_provider_plugin_id": (
                    conversation_authority_selection.agent_provider_plugin_id
                ),
                "web_presenter_session_id": web_presenter_session_id,
                "model_provider_id": selection.model_provider_id,
                "model_provider_plugin_id": selection.model_provider_plugin_id,
                "model_id": selection.model_id,
                "attachments": [_attachment_event_payload(item) for item in normalized_attachments],
                "attachment_egress_confirmed": attachment_egress_confirmed,
                "command_origin": origin,
            },
            run_limits=run_limits,
        ),
    )
    values = dict(
        turn_id=turn_id,
        conversation_id=session_id,
        submitted_message_id=message.message_id,
        submitted_content_object_id=message.content_object_id,
        selection=selection,
        execution_profile=execution_profile,
        state=AgentSessionTurnState.QUEUED,
        revision=1,
        command_origin=origin,
        reason_code="accepted",
        reason="Core durably accepted the turn for execution.",
        created_at=timestamp,
        updated_at=timestamp,
        attachments=normalized_attachments,
        attachment_egress_confirmed=attachment_egress_confirmed,
        conversation_authority_agent_provider_id=(
            conversation_authority_selection.agent_provider_id
        ),
        conversation_authority_agent_provider_plugin_id=(
            conversation_authority_selection.agent_provider_plugin_id
        ),
        web_presenter_session_id=web_presenter_session_id,
    )
    append = getattr(type(turns), "append_queued_acceptance", None)
    if callable(append) and not attachment_relation_ids:
        result = append(turns, scope=transaction_scope, events=events, fields=fields, values=values)
        if result is not NotImplemented:
            return result
    event = events.append_in_current_transaction(scope=transaction_scope, **fields)
    record = turns.insert_queued(AgentSessionTurnRecord(
        **values, accepted_event_id=event.id, accepted_event_sequence=event.sequence,
        latest_event_id=event.id, latest_event_sequence=event.sequence,
    ), attachment_relation_ids=attachment_relation_ids)

    return record


def record_submission_message(
    *, registry, scope, conversation_id, turn_id, content, content_store, actor_id, attachments, preceding_branes=(),
):
    def links(message_id):
        brane = RelationTargetType.BRANE
        return (
            RelationDraft(CORE_CONVERSATION_HAS_TURN_RELATION_TYPE, (
                _participant("conversation", brane, conversation_id, 1),
                _participant("turn", brane, turn_id, 2),
            )),
            RelationDraft(CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE, (
                _participant("turn", brane, turn_id, 1),
                _participant("message", brane, message_id, 2),
            )),
            *(RelationDraft(CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE, (
                _participant("turn", brane, turn_id, 1),
                _participant("artifact_version", brane, item.artifact_version_id, 2),
            )) for item in attachments),
        )

    message, relations = record_message_graph_with_links(
        registry=registry,
        scope=scope,
        conversation_id=conversation_id,
        content=content,
        content_store=content_store,
        actor_id=actor_id,
        links_for_message=links,
        planned_links=True,
        preceding_branes=preceding_branes,
    )
    return message, tuple(relation.id for relation in relations[2:])
