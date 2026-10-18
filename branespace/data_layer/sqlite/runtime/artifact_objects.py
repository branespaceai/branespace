"""Physical artifact references proven from the captured private graph."""

from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceOwnership
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.services.branes.identity_facts import (
    require_brane_fact,
    require_relation_fact,
)

_VERSION = "core.artifact.has_version"
_CONTENT = "core.artifact.has_content_object"


def _related(connection, relations, events, kind, role, identity):
    rows = connection.execute(
        "SELECT r.id FROM relations r JOIN relation_participants p ON p.relation_id=r.id "
        "WHERE r.relation_type=? AND p.role=? AND p.target_type='brane' AND p.target_id=? LIMIT 2",
        (kind, role, identity),
    ).fetchall()
    if len(rows) != 1:
        raise CoreStorageUnavailable("Backup artifact graph is missing or ambiguous.")
    relation = relations.get_relation(rows[0]["id"])
    if relation is None:
        raise CoreStorageUnavailable("Backup artifact relation is unavailable.")
    event = events.get_event(relation.source_event_id)
    return relation, event


def capture_artifact_object_relations(snapshot, *, branes, events, relations, ownership, limit):
    """Return content-relation ID -> (independently owned artifact, physical digest).

    An artifact is its own private resource and can outlive a conversation that
    used it. Conversation deletion does not fabricate artifact deletion authority.
    No path comes from a plugin or an event payload: object IDs remain SHA-256.
    """
    connection = snapshot._connection
    versions = connection.execute(
        "SELECT id FROM branes WHERE brane_type='core.artifact.version' ORDER BY id LIMIT ?",
        (limit + 1,),
    ).fetchall()
    if len(versions) > limit:
        raise CoreStorageUnavailable("Backup artifact inventory exceeds its reference bound.")
    result, owners, admitted_versions = {}, set(), set()
    for row in versions:
        snapshot.require_active()
        version = branes.get_brane(row["id"])
        created = None if version is None else events.get_event(version.source_event_id)
        require_brane_fact(version, created, brane_type="core.artifact.version")
        parent, parent_event = _related(
            connection, relations, events, _VERSION, "version", version.id
        )
        if len(parent.participants) != 2:
            raise CoreStorageUnavailable("Backup artifact version parent is invalid.")
        artifact_id = parent.participants[0].target_id
        require_relation_fact(
            parent,
            parent_event,
            relation_type=_VERSION,
            participants=(
                RelationParticipant("artifact", RelationTargetType.BRANE, artifact_id, 1),
                RelationParticipant("version", RelationTargetType.BRANE, version.id, 2),
            ),
        )
        artifact = branes.get_brane(artifact_id)
        root_fact = None if artifact is None else events.get_event(artifact.source_event_id)
        require_brane_fact(artifact, root_fact, brane_type="core.artifact")
        content, content_event = _related(
            connection, relations, events, _CONTENT, "version", version.id
        )
        if len(content.participants) != 2:
            raise CoreStorageUnavailable("Backup artifact content is invalid.")
        object_id = ObjectId(content.participants[1].target_id).value
        require_relation_fact(
            content,
            content_event,
            relation_type=_CONTENT,
            participants=(
                RelationParticipant("version", RelationTargetType.BRANE, version.id, 1),
                RelationParticipant("content", RelationTargetType.OBJECT, object_id, 2),
            ),
        )
        if (
            max(root_fact.sequence, created.sequence) >= parent_event.sequence
            or created.sequence >= content_event.sequence
        ):
            raise CoreStorageUnavailable(
                "Backup artifact relations precede their canonical identities."
            )
        if artifact_id not in owners:
            owned = connection.execute(
                "SELECT * FROM resource_ownerships WHERE resource_id=?",
                (artifact_id,),
            ).fetchone()
            if owned is None:
                raise CoreStorageUnavailable("Backup artifact has no private owner.")
            owner = ResourceOwnership(**dict(owned))
            ownership.require_private_scope(
                PrincipalScope(owner.principal_id, owner.private_space_id)
            )
            ownership._require_ownership_fact(owner)
            owners.add(artifact_id)
        if content.id in result:
            raise CoreStorageUnavailable("Backup artifact content graph is ambiguous.")
        result[content.id] = (artifact_id, object_id)
        admitted_versions.add((version.id, artifact_id, object_id))
    # Captured command metadata must not smuggle an unattested physical object.
    for row in connection.execute(
        "SELECT artifact_version_id,artifact_id,content_object_id FROM captured_artifact_versions"
    ):
        snapshot.require_active()
        if tuple(row) not in admitted_versions:
            raise CoreStorageUnavailable("Backup captured attachment has no canonical artifact.")
    snapshot.require_active()
    return result
