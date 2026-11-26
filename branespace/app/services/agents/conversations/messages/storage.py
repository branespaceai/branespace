"""Private local conversation graph composition on a supplied Core session."""

from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceAuthorityError
from branespace.kernel.domain.substrate.branes import RelationTargetType
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.services.branes.identity_facts import (
    require_brane_fact,
    require_relation_fact,
)
from branespace.kernel.services.branes.resource_ownership import record_resource_ownership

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
    return session.brane_commands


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


def require_owned_messages(session, identities):
    """Verify the exact parent, type and provenance of each selected message in this cut."""
    from branespace.kernel.ports.substrate.relations import RelationTargetWindow

    typed_owners = getattr(session.ownership, "get_owned_branes", None)
    if not callable(typed_owners):
        for identity in identities:
            if owned_message_parent(session, identity) is None:
                raise ResourceAuthorityError("Private message is unavailable.")
        return
    selectors = tuple(
        RelationTargetWindow("brane", identity, (CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,), 2)
        for identity in identities
    )
    windows = session.relations.read_matches(selectors)
    messages = session.branes.get_branes(identities)
    parents, links = [], []
    for identity, message, window in zip(identities, messages, windows, strict=True):
        if len(window) != 1 or message is None or message.id != identity:
            raise ResourceAuthorityError("Private message is unavailable.")
        link = window[0]
        matches = tuple(
            p
            for p in link.participants
            if p.role == "message"
            and p.target_type is RelationTargetType.BRANE
            and p.target_id == identity
        )
        parent = tuple(
            p.target_id
            for p in link.participants
            if p.role == "conversation" and p.target_type is RelationTargetType.BRANE
        )
        if len(link.participants) != 2 or len(matches) != 1 or len(parent) != 1:
            raise ResourceAuthorityError("Private message is unavailable.")
        links.append(link)
        parents.append(parent[0])
    ids = tuple(dict.fromkeys(value.source_event_id for value in (*messages, *links)))
    events = dict(zip(ids, session.events.get_events(ids), strict=True))
    for message, link in zip(messages, links, strict=True):
        require_brane_fact(
            message, events[message.source_event_id], brane_type=CORE_MESSAGE_BRANE_TYPE
        )
        require_relation_fact(
            link,
            events[link.source_event_id],
            relation_type=CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
            participants=link.participants,
        )
    ids = tuple(dict.fromkeys(parents))
    principal = personal_scope(session)
    for identity, brane in zip(ids, typed_owners(ids, principal), strict=True):
        if (
            brane is None
            or brane.id != identity
            or brane.brane_type != CORE_CONVERSATION_BRANE_TYPE
        ):
            raise ResourceAuthorityError("Private message is unavailable.")
