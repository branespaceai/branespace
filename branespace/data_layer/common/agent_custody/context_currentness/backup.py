"""Account for private tool exchanges and summaries in the native database backup."""

import json

from branespace.data_layer.common.agent_custody.currentness.parents import _read
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.kernel.domain.agents.sessions.deletion import (
    ConversationDeletion,
    require_deletion_provenance,
)
from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceOwnership
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_COVERAGE_RECORDED,
    CONTEXT_EVENT_SOURCE,
    CONTEXT_OPERATION_STARTED,
    CONTEXT_SUMMARY_BRANE,
    CONTEXT_TOOL_SOURCE_BRANE,
    CONTEXT_TOOL_SOURCE_RECORDED,
    CONVERSATION_TOOL_SOURCE,
    SUMMARY_CONTENT,
    SUMMARY_CONTENT_SCHEMA,
    TOOL_SOURCE_CONTENT,
    TOOL_SOURCE_FACT,
    TOOL_SOURCE_SCHEMA,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.models.context_journal import ContextToolSourceContent
from branespace.kernel.services.branes.identity_facts import require_relation_fact


def _unique_link(relations, events, resource_id, kind):
    rows = relations.list_relations_for_target_by_types(
        target_type="brane", target_id=resource_id, relation_types=(kind,), limit=2
    )
    if len(rows) != 1 or len(rows[0].participants) != 2:
        raise CoreStorageUnavailable("Backup context relation is missing or ambiguous.")
    link = rows[0]
    require_relation_fact(
        link,
        events.get_event(link.source_event_id),
        relation_type=kind,
        participants=link.participants,
    )
    return link


def _exchange_receipt(identity, object_id, relations, events):
    link = _unique_link(relations, events, identity, TOOL_SOURCE_FACT)
    target = link.participants[1].target_id
    if link.participants != (
        RelationParticipant("source", "brane", identity, 1),
        RelationParticipant("fact", "event", target, 2),
    ):
        raise CoreStorageUnavailable("Backup tool exchange receipt link is invalid.")
    fact = events.get_event(target)
    if (
        fact is None
        or fact.source != CONTEXT_EVENT_SOURCE
        or fact.event_type != CONTEXT_TOOL_SOURCE_RECORDED
        or fact.payload.get("source_id") != identity
        or fact.payload.get("source_revision") != object_id.value
        or fact.payload.get("content_digest") != object_id.value
        or fact.payload.get("portable_schema") != TOOL_SOURCE_SCHEMA
    ):
        raise CoreStorageUnavailable("Backup tool exchange contradicts its receipt.")
    return fact


def _summary_origin(connection, native, identity, events):
    # Deletion can remove links touching an original message. Its immutable
    # coverage and operation facts still identify the summary's conversation.
    records = _read(
        connection,
        f"SELECT DISTINCT {native.identity('operation_id')} AS operation_id "
        f"FROM {native.table('events')} e WHERE e.event_type={native.bind('coverage')} "
        f"AND e.source={native.bind('origin')} AND ({native.match('summary_id', value=native.bind('summary'))})",
        {
            "coverage": CONTEXT_COVERAGE_RECORDED,
            "origin": CONTEXT_EVENT_SOURCE,
            "summary": identity,
        },
        dialect=native.dialect,
        bound=2,
    )
    if len(records) == 1 and records[0]["operation_id"] is not None:
        starts = events.list_events_by_type(
            event_types=(CONTEXT_OPERATION_STARTED,),
            operation_id=records[0]["operation_id"],
            limit=2,
        )
        if len(starts) == 1 and starts[0].source == CONTEXT_EVENT_SOURCE:
            return starts[0]
    raise CoreStorageUnavailable("Backup summary origin is unavailable.")


def _require_deletion(connection, native, scope, origin, events):
    records = _read(
        connection,
        f"SELECT * FROM {native.table('private_conversation_deletions')} "
        f"WHERE conversation_id={native.bind('conversation')}",
        {"conversation": origin.payload["conversation_id"]},
        dialect=native.dialect,
        bound=1,
    )
    if not records:
        raise CoreStorageUnavailable("A live conversation's context body is missing.")
    deletion = ConversationDeletion(**records[0])
    fact = events.get_event(deletion.deletion_event_id)
    require_deletion_provenance(
        deletion,
        creation=events.get_event(deletion.conversation_event_id),
        ownership=events.get_event(deletion.ownership_event_id),
        deletion=fact,
    )
    if (deletion.principal_id, deletion.private_space_id) != (
        scope.principal_id,
        scope.private_space_id,
    ) or fact.sequence <= origin.sequence:
        raise CoreStorageUnavailable("The deletion does not cover this context body.")


def _context_relation(row, snapshot, native, ownership, relations, events, content_store):
    identity = row["id"]
    owner = ResourceOwnership(
        identity,
        row["principal_id"],
        row["private_space_id"],
        row["ownership_relation_id"],
        row["source_event_id"],
    )
    scope = PrincipalScope(owner.principal_id, owner.private_space_id)
    ownership.require_private_scope(scope)
    if ownership._require_ownership_fact(owner).brane_type != row["brane_type"]:
        raise CoreStorageUnavailable("Backup context ownership contradicts its resource.")
    is_tool = row["brane_type"] == CONTEXT_TOOL_SOURCE_BRANE
    kind, role, schema = (
        (TOOL_SOURCE_CONTENT, "source", TOOL_SOURCE_SCHEMA)
        if is_tool
        else (SUMMARY_CONTENT, "summary", SUMMARY_CONTENT_SCHEMA)
    )
    link = _unique_link(relations, events, identity, kind)
    object_id = ObjectId(link.participants[1].target_id)
    if link.participants != (
        RelationParticipant(role, "brane", identity, 1),
        RelationParticipant("content", "object", object_id.value, 2),
    ):
        raise CoreStorageUnavailable("Backup context content relation is invalid.")
    receipt = _exchange_receipt(identity, object_id, relations, events) if is_tool else None
    if row["schema_id"] is None:
        # Permanent deletion removes these private bodies while retaining audit
        # branes. A missing live reference must still stop the backup.
        origin = receipt or _summary_origin(snapshot._connection, native, identity, events)
        _require_deletion(snapshot._connection, native, scope, origin, events)
        return link.id
    if row["schema_id"] != schema or row["object_id"] != object_id.value:
        raise CoreStorageUnavailable("Backup context content contradicts its canonical relation.")
    reference = dict(brane_id=identity, schema_id=schema, object_id=object_id)
    size = content_store.inspect_reference(**reference).size_bytes
    body = content_store.read(**reference, max_bytes=size)
    if body is None:
        raise CoreStorageUnavailable("Backup context body is unavailable.")
    if is_tool:
        parent = _unique_link(relations, events, identity, CONVERSATION_TOOL_SOURCE)
        if parent.participants != (
            RelationParticipant("conversation", "brane", receipt.payload["conversation_id"], 1),
            RelationParticipant("source", "brane", identity, 2),
        ):
            raise CoreStorageUnavailable(
                "Backup tool exchange belongs to a different conversation."
            )
        ContextToolSourceContent(
            receipt.payload["model_call_id"], receipt.payload["entry_count"], body
        )
    else:
        value = json.loads(body)
        if (
            type(value) is not dict
            or set(value) != {"text"}
            or type(value["text"]) is not str
            or not value["text"]
        ):
            raise CoreStorageUnavailable("Backup summary body is invalid.")
    return link.id


def capture_context_content_relations(
    snapshot, *, dialect, ownership, relations, events, content_store, limit
):
    """Enumerate the branes independently of their bodies or object relations."""
    snapshot.require_active()
    native = _Native(dialect)
    end = f"LIMIT {limit + 1}"
    if dialect == "oracle":
        end = f"FETCH FIRST {limit + 1} ROWS ONLY"
    elif dialect == "sqlserver":
        end = f"OFFSET 0 ROWS FETCH NEXT {limit + 1} ROWS ONLY"
    rows = _read(
        snapshot._connection,
        f"SELECT b.id,b.brane_type,o.principal_id,o.private_space_id,o.ownership_relation_id,"
        f"o.source_event_id,c.schema_id,c.object_id FROM {native.table('branes')} b "
        f"LEFT JOIN {native.table('resource_ownerships')} o ON o.resource_id=b.id "
        f"LEFT JOIN {native.table('structured_content_references')} c ON c.brane_id=b.id "
        f"WHERE b.brane_type IN ({native.bind('tool_kind')},{native.bind('summary_kind')}) "
        f"ORDER BY b.id {end}",
        {"tool_kind": CONTEXT_TOOL_SOURCE_BRANE, "summary_kind": CONTEXT_SUMMARY_BRANE},
        dialect=dialect,
        bound=limit + 1,
    )
    if len(rows) > limit:
        raise CoreStorageUnavailable("Backup context inventory exceeds its reference bound.")
    admitted = set()
    try:
        for row in rows:
            snapshot.require_active()
            link = _context_relation(
                row, snapshot, native, ownership, relations, events, content_store
            )
            if link in admitted:
                raise CoreStorageUnavailable("Backup context content has ambiguous references.")
            admitted.add(link)
    except ValueError, KeyError, TypeError:
        raise CoreStorageUnavailable("Backup context facts are invalid.") from None
    snapshot.require_active()
    return admitted
