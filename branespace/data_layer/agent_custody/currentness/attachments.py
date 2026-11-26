"""Detached exact input-attachment facts; no object-store access under a DB lease."""

from branespace.kernel.domain.agents.sessions.session_turns import (
    CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.ports.substrate.relations import RelationMatch
from branespace.kernel.ports.tools.currentness import FunctionToolAttachmentFacts


def _coordinates(turn_id, item):
    return (
        (
            "core.artifact.has_version",
            (
                RelationParticipant("artifact", RelationTargetType.BRANE, item.artifact_id, 1),
                RelationParticipant(
                    "version", RelationTargetType.BRANE, item.artifact_version_id, 2
                ),
            ),
        ),
        (
            "core.artifact.has_content_object",
            (
                RelationParticipant(
                    "version", RelationTargetType.BRANE, item.artifact_version_id, 1
                ),
                RelationParticipant(
                    "content", RelationTargetType.OBJECT, item.content_object_id, 2
                ),
            ),
        ),
        (
            CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
            (
                RelationParticipant("turn", RelationTargetType.BRANE, turn_id, 1),
                RelationParticipant(
                    "artifact_version", RelationTargetType.BRANE, item.artifact_version_id, 2
                ),
            ),
        ),
    )


def acquire_attachments(session, request):
    items = request.expected_turn.attachments
    if not items:
        return ()
    ids = tuple(
        dict.fromkeys(
            identity
            for item in items
            for identity in (
                item.artifact_id,
                item.artifact_version_id,
            )
        )
    )
    branes = dict(zip(ids, session.branes.get_branes(ids), strict=True))
    artifact_ids = tuple(dict.fromkeys(item.artifact_id for item in items))
    ownership = dict(
        zip(
            artifact_ids,
            session.ownership.get_owned_many(
                artifact_ids,
                request.expected_principal,
            ),
            strict=True,
        )
    )
    selectors = tuple(
        RelationMatch(kind, participants)
        for item in items
        for kind, participants in _coordinates(request.expected_turn.turn_id, item)
    )
    matches = session.relations.read_matches(selectors)
    if len(matches) != len(selectors) or any(len(group) > 1 for group in matches):
        raise ValueError("Input attachment relations are ambiguous.")
    sources = tuple(
        dict.fromkeys(
            item.source_event_id
            for item in (
                *(brane for brane in branes.values() if brane is not None),
                *(relation for group in matches for relation in group),
            )
        )
    )
    events = dict(zip(sources, session.events.get_events(sources), strict=True))
    values = []
    for i, item in enumerate(items):
        artifact, version = branes[item.artifact_id], branes[item.artifact_version_id]
        creation = tuple(
            events[obj.source_event_id]
            for obj in (artifact, version)
            if obj is not None and events[obj.source_event_id] is not None
        )
        relations = tuple(relation for group in matches[3 * i : 3 * i + 3] for relation in group)
        evidence = tuple(
            events[relation.source_event_id]
            for relation in relations
            if events[relation.source_event_id] is not None
        )
        values.append(
            FunctionToolAttachmentFacts(
                item,
                artifact,
                version,
                creation,
                ownership[item.artifact_id],
                relations,
                evidence,
            )
        )
    return tuple(values)
