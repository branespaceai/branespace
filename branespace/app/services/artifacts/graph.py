"""Prove an exact private artifact version in the caller's selected snapshot."""

from branespace.app.services.artifacts.publication import (
    CORE_ARTIFACT_BRANE_TYPE,
    CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE,
    CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE,
    CORE_ARTIFACT_VERSION_BRANE_TYPE,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    CORE_CONVERSATION_TURN_BRANE_TYPE,
    CORE_CONVERSATION_TURN_GENERATED_ARTIFACT_VERSION_RELATION_TYPE,
)
from branespace.kernel.domain.governance.identity import ResourceAuthorityError
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.services.branes.identity_facts import (
    require_brane_fact,
    require_relation_fact,
)


def require_owned_artifact_version(
    session, principal_scope, *, artifact_id, version_id, content_object_id
):
    if session.ownership.get_owned(artifact_id, principal_scope) is None:
        raise ResourceAuthorityError("Private artifact ownership is unavailable.")
    creation = []
    for identity, brane_type in (
        (artifact_id, CORE_ARTIFACT_BRANE_TYPE),
        (version_id, CORE_ARTIFACT_VERSION_BRANE_TYPE),
    ):
        brane = session.branes.get_brane(identity)
        event = None if brane is None else session.events.get_event(brane.source_event_id)
        require_brane_fact(brane, event, brane_type=brane_type)
        creation.append(event.sequence)
    version_relation = require_artifact_relation(
        session,
        CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE,
        (
            RelationParticipant("artifact", RelationTargetType.BRANE, artifact_id, 1),
            RelationParticipant("version", RelationTargetType.BRANE, version_id, 2),
        ),
    )
    content_relation = require_artifact_relation(
        session,
        CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE,
        (
            RelationParticipant("version", RelationTargetType.BRANE, version_id, 1),
            RelationParticipant("content", RelationTargetType.OBJECT, content_object_id, 2),
        ),
    )
    if max(creation) >= version_relation.sequence or creation[1] >= content_relation.sequence:
        raise ResourceAuthorityError("Artifact graph precedes its canonical material identities.")
    return max(version_relation.sequence, content_relation.sequence)


def require_artifact_relation(session, relation_type, participants):
    relation = session.relations.find_relation_by_type_and_participants(
        relation_type=relation_type, participants=participants
    )
    event = None if relation is None else session.events.get_event(relation.source_event_id)
    require_relation_fact(relation, event, relation_type=relation_type, participants=participants)
    return event


def require_owned_generated_artifact(
    session, principal_scope, *, artifact, turn_id, completion_sequence
):
    """Prove the private output graph shared by transcript and relevance readers."""
    graph_sequence = require_owned_artifact_version(
        session,
        principal_scope,
        artifact_id=artifact.artifact_id,
        version_id=artifact.artifact_version_id,
        content_object_id=artifact.content_object_id,
    )
    turn = session.branes.get_brane(turn_id)
    created = None if turn is None else session.events.get_event(turn.source_event_id)
    require_brane_fact(turn, created, brane_type=CORE_CONVERSATION_TURN_BRANE_TYPE)
    generated = require_artifact_relation(
        session,
        CORE_CONVERSATION_TURN_GENERATED_ARTIFACT_VERSION_RELATION_TYPE,
        (
            RelationParticipant("turn", RelationTargetType.BRANE, turn_id, 1),
            RelationParticipant("artifact", RelationTargetType.BRANE, artifact.artifact_id, 2),
            RelationParticipant(
                "version", RelationTargetType.BRANE, artifact.artifact_version_id, 3
            ),
        ),
    )
    if not max(graph_sequence, created.sequence) < generated.sequence < completion_sequence:
        raise ResourceAuthorityError("Generated artifact graph does not precede its completion.")
