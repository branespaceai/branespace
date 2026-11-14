"""Canonical queued-turn graph and projection in the caller-owned transaction."""

from branespace.app.services.agents.conversations.messages.message_graph import (
    record_message_graph_in_current_transaction,
)
from branespace.app.services.agents.sessions.lifecycle.completion_graph import (
    _attachment_event_payload,
    _create_relation,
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
from branespace.kernel.domain.substrate.branes import RelationTargetType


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
    turn_brane = registry.create_brane_in_current_transaction(
        scope=transaction_scope,
        brane_type=CORE_CONVERSATION_TURN_BRANE_TYPE,
        actor_id=actor_id,
    )
    message = record_message_graph_in_current_transaction(
        registry=registry,
        scope=transaction_scope,
        conversation_id=session_id,
        content=stored_input,
        content_store=content_store,
        actor_id=actor_id,
    )
    _create_relation(
        registry,
        transaction_scope,
        relation_type=CORE_CONVERSATION_HAS_TURN_RELATION_TYPE,
        actor_id=actor_id,
        participants=(
            _participant("conversation", RelationTargetType.BRANE, session_id, 1),
            _participant("turn", RelationTargetType.BRANE, turn_brane.id, 2),
        ),
    )
    _create_relation(
        registry,
        transaction_scope,
        relation_type=(CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE),
        actor_id=actor_id,
        participants=(
            _participant("turn", RelationTargetType.BRANE, turn_brane.id, 1),
            _participant("message", RelationTargetType.BRANE, message.message_id, 2),
        ),
    )
    attachment_relation_ids = tuple(
        _create_relation(
            registry,
            transaction_scope,
            relation_type=(CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE),
            actor_id=actor_id,
            participants=(
                _participant(
                    "turn",
                    RelationTargetType.BRANE,
                    turn_brane.id,
                    1,
                ),
                _participant(
                    "artifact_version",
                    RelationTargetType.BRANE,
                    attachment.artifact_version_id,
                    2,
                ),
            ),
        ).id
        for attachment in normalized_attachments
    )
    accepted_event = events.append_in_current_transaction(
        scope=transaction_scope,
        event_type=AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
        actor_id=actor_id,
        source=AGENT_SESSION_TURN_EVENT_SOURCE,
        payload=accepted_turn_event_payload(
            {
                "turn_id": turn_brane.id,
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
    record = turns.insert_queued(
        AgentSessionTurnRecord(
            turn_id=turn_brane.id,
            conversation_id=session_id,
            submitted_message_id=message.message_id,
            submitted_content_object_id=message.content_object_id,
            selection=selection,
            execution_profile=execution_profile,
            state=AgentSessionTurnState.QUEUED,
            revision=1,
            command_origin=origin,
            accepted_event_id=accepted_event.id,
            accepted_event_sequence=accepted_event.sequence,
            latest_event_id=accepted_event.id,
            latest_event_sequence=accepted_event.sequence,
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
        ),
        attachment_relation_ids=attachment_relation_ids,
    )

    return record
