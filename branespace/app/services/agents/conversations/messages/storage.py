"""Private local conversation graph composition on a supplied Core session."""

from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceAuthorityError
from branespace.kernel.domain.substrate.branes import RelationTargetType
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.services.branes.identity_facts import (
    require_brane_fact,
    require_relation_fact,
)
from branespace.kernel.services.branes.resource_ownership import record_resource_ownership
from branespace.kernel.services.branes.service import BraneRegistryService

from ..contracts.identities import (
    CORE_CONVERSATION_BRANE_TYPE,
    CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
    CORE_MESSAGE_BRANE_TYPE,
)


def personal_scope(session):
    identity = session.local_identity.read()
    if identity is None:
        raise ConversationStorageError("Personal identity is not initialized.")
    principal = PrincipalScope(identity.principal_id, identity.private_space_id)
    session.ownership.require_private_scope(principal)
    return principal


def registry_for(session):
    return BraneRegistryService(
        branes=session.branes,
        relations=session.relations,
        events=session.events,
        transactions=session.transactions,
    )


def create_owned_conversation(session, scope, *, actor_id):
    session.require_participants(scope)
    principal = personal_scope(session)
    registry = registry_for(session)
    conversation = registry.create_brane_in_current_transaction(
        scope=scope,
        brane_type=CORE_CONVERSATION_BRANE_TYPE,
        actor_id=actor_id,
    )
    record_resource_ownership(
        registry=registry,
        ownership=session.ownership,
        transaction_scope=scope,
        principal_scope=principal,
        resource_id=conversation.id,
        actor_id=actor_id,
    )
    event = session.events.get_event(conversation.source_event_id)
    if event is None:
        raise ConversationStorageError("Conversation source event is unavailable.")
    session.conversations.insert_session_metadata(
        conversation_id=conversation.id,
        source_event_id=event.id,
        source_event_sequence=event.sequence,
        timestamp=event.created_at,
    )
    return conversation


def owned_conversation(session, conversation_id):
    principal = personal_scope(session)
    if session.ownership.get_owned(conversation_id, principal) is None:
        return None
    conversation = session.branes.get_brane(conversation_id)
    if conversation is None or conversation.brane_type != CORE_CONVERSATION_BRANE_TYPE:
        return None
    return conversation


def require_owned_conversation(session, conversation_id):
    conversation = owned_conversation(session, conversation_id)
    if conversation is None:
        raise ResourceAuthorityError("Private conversation is unavailable.")
    return conversation


def owned_message_parent(session, message_id):
    """A message inherits authority from exactly one checked conversation parent."""
    relations = session.relations.list_relations_for_target_by_types(
        target_type="brane",
        target_id=message_id,
        relation_types=(CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,),
        limit=2,
    )
    if len(relations) != 1:
        return None
    relation = relations[0]
    messages = [
        p
        for p in relation.participants
        if p.role == "message"
        and p.target_type is RelationTargetType.BRANE
        and p.target_id == message_id
    ]
    parents = [
        p
        for p in relation.participants
        if p.role == "conversation" and p.target_type is RelationTargetType.BRANE
    ]
    if len(relation.participants) != 2 or len(messages) != 1 or len(parents) != 1:
        return None
    require_relation_fact(
        relation,
        session.events.get_event(relation.source_event_id),
        relation_type=CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
        participants=relation.participants,
    )
    message = session.branes.get_brane(message_id)
    require_brane_fact(
        message,
        None if message is None else session.events.get_event(message.source_event_id),
        brane_type=CORE_MESSAGE_BRANE_TYPE,
    )
    return owned_conversation(session, parents[0].target_id)
