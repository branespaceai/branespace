"""Exact accepted and generated artifact graph validation."""

from __future__ import annotations

from pathlib import Path

from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionConflict,
    AgentSessionUnavailable,
)
from branespace.app.services.artifacts.publication import (
    CORE_ARTIFACT_BRANE_TYPE,
    CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE,
    CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE,
    CORE_ARTIFACT_VERSION_BRANE_TYPE,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.agents.sessions.session_turns import (
    CORE_CONVERSATION_TURN_BRANE_TYPE,
    CORE_CONVERSATION_TURN_GENERATED_ARTIFACT_VERSION_RELATION_TYPE,
    CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
    AgentSessionTurnAttachment,
    AgentSessionTurnOutputArtifact,
)
from branespace.kernel.domain.substrate.branes import (
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
)


def _require_current_attachment_graph(
    connection,
    *,
    app_home: Path,
    attachments: tuple[AgentSessionTurnAttachment, ...],
) -> None:
    if not attachments:
        return
    branes = SQLiteBraneStore(connection)
    relations = SQLiteRelationStore(connection)
    objects = LocalObjectStore(root=app_home / "objects")
    for attachment in attachments:
        artifact = branes.get_brane(attachment.artifact_id)
        version = branes.get_brane(attachment.artifact_version_id)
        if artifact is None or artifact.brane_type != CORE_ARTIFACT_BRANE_TYPE:
            raise AgentSessionConflict("selected attachment artifact is unavailable.")
        if version is None or version.brane_type != CORE_ARTIFACT_VERSION_BRANE_TYPE:
            raise AgentSessionConflict("selected attachment version is unavailable.")
        artifact_version = relations.find_relation_by_type_and_participants(
            relation_type=CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE,
            participants=(
                RelationParticipant(
                    role="artifact",
                    target_type=RelationTargetType.BRANE,
                    target_id=attachment.artifact_id,
                    position=1,
                ),
                RelationParticipant(
                    role="version",
                    target_type=RelationTargetType.BRANE,
                    target_id=attachment.artifact_version_id,
                    position=2,
                ),
            ),
        )
        version_content = relations.find_relation_by_type_and_participants(
            relation_type=CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE,
            participants=(
                RelationParticipant(
                    role="version",
                    target_type=RelationTargetType.BRANE,
                    target_id=attachment.artifact_version_id,
                    position=1,
                ),
                RelationParticipant(
                    role="content",
                    target_type=RelationTargetType.OBJECT,
                    target_id=attachment.content_object_id,
                    position=2,
                ),
            ),
        )
        if artifact_version is None or version_content is None:
            raise AgentSessionConflict("selected attachment graph is unavailable.")
        try:
            stored = objects.inspect_metadata(ObjectId(attachment.content_object_id))
        except (OSError, ObjectNotFoundError, ObjectStoreIntegrityError) as exc:
            raise AgentSessionConflict("selected attachment content is unavailable.") from exc
        if stored.size_bytes != attachment.size_bytes:
            raise AgentSessionConflict("selected attachment content size is invalid.")


def _require_output_artifact_graph(
    connection,
    *,
    turn_id: str,
    artifact: AgentSessionTurnOutputArtifact,
) -> None:
    branes = SQLiteBraneStore(connection)
    relations = SQLiteRelationStore(connection)
    turn = branes.get_brane(turn_id)
    artifact_brane = branes.get_brane(artifact.artifact_id)
    version = branes.get_brane(artifact.artifact_version_id)
    if turn is None or turn.brane_type != CORE_CONVERSATION_TURN_BRANE_TYPE:
        raise AgentSessionUnavailable("Agent output artifact turn is unavailable.")
    if artifact_brane is None or artifact_brane.brane_type != CORE_ARTIFACT_BRANE_TYPE:
        raise AgentSessionUnavailable("Agent output artifact is unavailable.")
    if version is None or version.brane_type != CORE_ARTIFACT_VERSION_BRANE_TYPE:
        raise AgentSessionUnavailable("Agent output artifact version is unavailable.")
    expected = (
        (
            CORE_CONVERSATION_TURN_GENERATED_ARTIFACT_VERSION_RELATION_TYPE,
            (
                RelationParticipant(
                    role="turn", target_type=RelationTargetType.BRANE, target_id=turn_id, position=1
                ),
                RelationParticipant(
                    role="artifact",
                    target_type=RelationTargetType.BRANE,
                    target_id=artifact.artifact_id,
                    position=2,
                ),
                RelationParticipant(
                    role="version",
                    target_type=RelationTargetType.BRANE,
                    target_id=artifact.artifact_version_id,
                    position=3,
                ),
            ),
        ),
        (
            CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE,
            (
                RelationParticipant(
                    role="artifact",
                    target_type=RelationTargetType.BRANE,
                    target_id=artifact.artifact_id,
                    position=1,
                ),
                RelationParticipant(
                    role="version",
                    target_type=RelationTargetType.BRANE,
                    target_id=artifact.artifact_version_id,
                    position=2,
                ),
            ),
        ),
        (
            CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE,
            (
                RelationParticipant(
                    role="version",
                    target_type=RelationTargetType.BRANE,
                    target_id=artifact.artifact_version_id,
                    position=1,
                ),
                RelationParticipant(
                    role="content",
                    target_type=RelationTargetType.OBJECT,
                    target_id=artifact.content_object_id,
                    position=2,
                ),
            ),
        ),
    )
    if any(
        relations.find_relation_by_type_and_participants(
            relation_type=relation_type,
            participants=participants,
        )
        is None
        for relation_type, participants in expected
    ):
        raise AgentSessionUnavailable("Agent output artifact graph is unavailable.")


def _require_input_artifact_graph(
    connection,
    *,
    app_home: Path,
    turn_id: str,
    attachment: AgentSessionTurnAttachment,
) -> None:
    branes = SQLiteBraneStore(connection)
    relations = SQLiteRelationStore(connection)
    turn = branes.get_brane(turn_id)
    if turn is None or turn.brane_type != CORE_CONVERSATION_TURN_BRANE_TYPE:
        raise AgentSessionUnavailable("Agent session attachment turn is unavailable.")
    relation = relations.find_relation_by_type_and_participants(
        relation_type=CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
        participants=(
            RelationParticipant(
                role="turn", target_type=RelationTargetType.BRANE, target_id=turn_id, position=1
            ),
            RelationParticipant(
                role="artifact_version",
                target_type=RelationTargetType.BRANE,
                target_id=attachment.artifact_version_id,
                position=2,
            ),
        ),
    )
    if relation is None:
        raise AgentSessionUnavailable("Agent session attachment graph is unavailable.")
    try:
        _require_current_attachment_graph(
            connection,
            app_home=app_home,
            attachments=(attachment,),
        )
    except AgentSessionConflict as exc:
        raise AgentSessionUnavailable("Agent session attachment graph is unavailable.") from exc
