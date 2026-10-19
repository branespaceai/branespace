"""Native backup/deletion facts for the existing tool-result capture contract."""

from uuid import UUID, uuid5

from branespace.kernel.domain.extensions.plugin_views import (
    PLUGIN_VIEW_RESULT_BRANE_TYPE as BRANE_TYPE,
)
from branespace.kernel.domain.extensions.plugin_views import PLUGIN_VIEW_RESULT_EVENT as EVENT
from branespace.kernel.domain.extensions.plugin_views import (
    PLUGIN_VIEW_RESULT_RELATION_TYPE as RELATION_TYPE,
)
from branespace.kernel.domain.extensions.plugin_views import PLUGIN_VIEW_RESULT_SOURCE as SOURCE
from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceOwnership
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


def require_capture_identity(event):
    """Identity comes from the canonical receipt, never a mutable relation alone."""
    try:
        value = event.payload
        if (
            event.event_type != EVENT
            or event.source != SOURCE
            or type(value["schema_version"]) is not int
            or value["schema_version"] != 1
            or value["result_id"]
            != str(uuid5(UUID(value["invocation_id"]), value["view"]["view_type_id"]))
            or type(value["content_size_bytes"]) is not int
            or not 0 < value["content_size_bytes"] <= 32768
        ):
            raise ValueError
        for field in ("conversation_id", "turn_id", "job_id", "run_id", "settlement_event_id"):
            if str(UUID(value[field])) != value[field]:
                raise ValueError
        ObjectId(value["content_object_id"])
        return value["result_id"]
    except AttributeError, KeyError, TypeError, ValueError:
        raise CoreStorageUnavailable("Tool-result capture provenance is invalid.") from None


def deletion_result_inventory(rows, *, decode_event, conversation_id):
    """Return only live result branes owned by exact conversation capture facts."""
    result, objects = [], set()
    for row in rows:
        event = decode_event(row)
        identity = require_capture_identity(event)
        if identity != row["live_result_id"] or event.payload["conversation_id"] != conversation_id:
            raise CoreStorageUnavailable("Tool-result deletion provenance is invalid.")
        result.append(identity)
        objects.add(event.payload["content_object_id"])
    return tuple(result), objects


def capture_tool_result_relations(
    snapshot, *, result_ids, branes, events, relations, ownership, content_store, load_owner, limit
):
    """Validate retained snapshots; their bytes belong only in the native DB archive.

    This proves custody, not today's renderer or permission eligibility. Restored
    display still goes through the usual current-owner and renderer checks.
    """
    if len(result_ids) > limit:
        raise CoreStorageUnavailable("Backup tool-result inventory exceeds its reference bound.")
    admitted, owners = set(), set()
    for identity in result_ids:
        snapshot.require_active()
        brane = branes.get_brane(identity)
        event = None if brane is None else events.get_event(brane.source_event_id)
        captured = require_capture_identity(event)
        if captured != identity or brane.brane_type != BRANE_TYPE:
            raise CoreStorageUnavailable("Backup tool-result identity is inconsistent.")
        value = event.payload
        relation = relations.get_relation(identity)
        if (
            relation is None
            or relation.relation_type != RELATION_TYPE
            or relation.source_event_id != event.id
            or relation.schema_version != 1
            or relation.weight != 1.0
            or relation.participants
            != (
                RelationParticipant("result", RelationTargetType.BRANE, identity, 1),
                RelationParticipant(
                    "invocation", RelationTargetType.BRANE, value["invocation_id"], 2
                ),
                RelationParticipant(
                    "conversation", RelationTargetType.BRANE, value["conversation_id"], 3
                ),
                RelationParticipant(
                    "content", RelationTargetType.OBJECT, value["content_object_id"], 4
                ),
            )
        ):
            raise CoreStorageUnavailable("Backup tool-result content graph is inconsistent.")
        if value["conversation_id"] not in owners:
            row = load_owner(value["conversation_id"])
            if row is None:
                raise CoreStorageUnavailable(
                    "Backup tool-result conversation has no private owner."
                )
            owner = ResourceOwnership(**dict(row))
            ownership.require_private_scope(
                PrincipalScope(owner.principal_id, owner.private_space_id)
            )
            ownership._require_ownership_fact(owner)
            owners.add(value["conversation_id"])
        content = content_store.read(
            brane_id=identity,
            schema_id=BRANE_TYPE,
            object_id=ObjectId(value["content_object_id"]),
            max_bytes=32768,
        )
        if content is None or len(content) != value["content_size_bytes"]:
            raise CoreStorageUnavailable("Backup tool-result content is unavailable.")
        admitted.add(identity)
    snapshot.require_active()
    return admitted
