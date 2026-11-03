"""Detached exact input-attachment facts; no object-store access under a DB lease."""

from branespace.kernel.domain.agents.sessions.session_turns import (
    CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.ports.tools.currentness import FunctionToolAttachmentFacts


def acquire_attachments(session, request):
    values = []
    for item in request.expected_turn.attachments:
        artifact = session.branes.get_brane(item.artifact_id)
        version = session.branes.get_brane(item.artifact_version_id)
        creation = tuple(
            event for brane in (artifact, version)
            if brane is not None
            if (event := session.events.get_event(brane.source_event_id)) is not None
        )
        ownership = session.ownership.get_owned(item.artifact_id, request.expected_principal)
        coordinates = (
            ("core.artifact.has_version", (
                RelationParticipant("artifact", RelationTargetType.BRANE, item.artifact_id, 1),
                RelationParticipant("version", RelationTargetType.BRANE, item.artifact_version_id, 2),
            )),
            ("core.artifact.has_content_object", (
                RelationParticipant("version", RelationTargetType.BRANE, item.artifact_version_id, 1),
                RelationParticipant("content", RelationTargetType.OBJECT, item.content_object_id, 2),
            )),
            (CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE, (
                RelationParticipant("turn", RelationTargetType.BRANE, request.expected_turn.turn_id, 1),
                RelationParticipant("artifact_version", RelationTargetType.BRANE,
                                    item.artifact_version_id, 2),
            )),
        )
        relations = tuple(
            relation for kind, participants in coordinates
            if (relation := session.relations.find_relation_by_type_and_participants(
                relation_type=kind, participants=participants,
            )) is not None
        )
        events = tuple(
            event for relation in relations
            if (event := session.events.get_event(relation.source_event_id)) is not None
        )
        values.append(FunctionToolAttachmentFacts(
            item, artifact, version, creation, ownership, relations, events,
        ))
    return tuple(values)
