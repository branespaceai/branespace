"""Shared backup provenance checks for historical Core-owned domain record objects."""

import json

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.domain_records import (
    validate_domain_record_action_id,
    validate_domain_record_revision,
    validate_domain_record_uuid,
)
from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceOwnership
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.services.branes.identity_facts import (
    require_brane_fact,
    require_relation_fact,
)

_RECORD_EVENT_PAGE_SIZE = 256

_FACT_KEYS = frozenset(
    (
        "schema_version",
        "declaring_plugin_id",
        "record_type_id",
        "declaration_digest",
        "action_id",
        "record_id",
        "revision",
        "version_brane_id",
        "content_object_id",
    )
)

_PROJECTED_KEYS = (
    "record_id",
    "current_version_brane_id",
    "content_object_id",
    "revision",
    "declaring_plugin_id",
    "record_type_id",
    "declaration_digest",
)


def record_fact_metadata(event):
    values = event.payload
    if (
        set(values) != _FACT_KEYS
        or type(values["schema_version"]) is not int
        or values["schema_version"] != 1
        or event.source != "kernel.domain_records"
    ):
        raise CoreStorageUnavailable("Backup record fact has an unsupported contract.")
    for key in ("declaring_plugin_id", "record_type_id"):
        value = values[key]
        if type(value) is not str or not value or value.strip() != value:
            raise CoreStorageUnavailable("Backup record identity is invalid.")
    digest = values["declaration_digest"]
    if (
        type(digest) is not str
        or len(digest) != 71
        or not digest.startswith("sha256:")
        or any(c not in "0123456789abcdef" for c in digest[7:])
    ):
        raise CoreStorageUnavailable("Backup record declaration identity is invalid.")
    validate_domain_record_action_id(values["action_id"])
    validate_domain_record_uuid("record_id", values["record_id"])
    validate_domain_record_uuid("version_brane_id", values["version_brane_id"])
    validate_domain_record_revision(values["revision"], field_name="revision")
    ObjectId(values["content_object_id"])
    return tuple(
        values[key]
        for key in (
            "record_id",
            "version_brane_id",
            "content_object_id",
            "revision",
            "declaring_plugin_id",
            "record_type_id",
            "declaration_digest",
        )
    )


def require_backup_brane(branes, events, identity, before):
    brane = branes.get_brane(identity)
    fact = None if brane is None else events.get_event(brane.source_event_id)
    if brane is None:
        raise CoreStorageUnavailable("Backup record has no canonical brane.")
    require_brane_fact(brane, fact, brane_type=brane.brane_type)
    if fact.sequence >= before:
        raise CoreStorageUnavailable("Backup record brane follows its lifecycle fact.")
    return brane, fact


def relation_query_bindings(participants):
    left, right = participants
    return (
        left.role,
        left.target_type.value,
        left.target_id,
        left.position,
        right.role,
        right.target_type.value,
        right.target_id,
        right.position,
    )


def verify_backup_relation(relations, events, rows, participants, fact, after):
    if len(rows) != 1:
        raise CoreStorageUnavailable("Backup record content graph is missing or ambiguous.")
    relation = relations.get_relation(rows[0]["id"])
    event = None if relation is None else events.get_event(relation.source_event_id)
    if relation is None:
        raise CoreStorageUnavailable("Backup record relation is unavailable.")
    require_relation_fact(
        relation, event, relation_type=relation.relation_type, participants=participants
    )
    if not after < event.sequence < fact.sequence or event.actor_id != fact.actor_id:
        raise CoreStorageUnavailable("Backup record relation provenance differs.")
    return relation


def verify_backup_database_document(content_store, reference, version_id, object_id):
    if reference is None:
        raise CoreStorageUnavailable("Backup record database content reference is unavailable.")
    try:
        content = content_store.read(
            brane_id=version_id,
            schema_id=reference["schema_id"],
            object_id=ObjectId(object_id),
            max_bytes=65_536,
        )
        if content is None:
            raise ValueError
        envelope = json.loads(content)
        if (
            set(envelope) != {"record_schema_id", "value"}
            or envelope["record_schema_id"] != reference["schema_id"]
            or type(envelope["value"]) is not dict
            or canonical_json_bytes(envelope) != content
        ):
            raise ValueError
    except ObjectNotFoundError, ObjectStoreIntegrityError, ValueError:
        raise CoreStorageUnavailable("Backup record database content is invalid.") from None


def record_event_rows(snapshot, fetch_page, limit):
    """Finish each native read before checking its facts on the same connection."""
    # Each retained version has one create/replace fact and at most one tombstone.
    remaining = 2 * limit
    after = 0
    while True:
        snapshot.require_active()
        size = min(_RECORD_EVENT_PAGE_SIZE, remaining + 1)
        rows = fetch_page(snapshot._connection, after, size)
        if len(rows) > remaining:
            raise CoreStorageUnavailable("Backup exceeds its record provenance limit.")
        for row in rows:
            if row["sequence"] <= after:
                raise CoreStorageUnavailable("Backup record event order is invalid.")
            after = row["sequence"]
            yield row
        if len(rows) < size:
            return
        remaining -= len(rows)


def collect_verified_record_object_relations(
    snapshot,
    fetch_events,
    *,
    parse_event,
    parse_metadata,
    fetch_brane,
    fetch_owner_row,
    fetch_relation,
    verify_document,
    fetch_projected_rows,
    branes,
    events,
    relations,
    ownership,
    content_store,
    limit,
):
    result, versions, revisions, owners = {}, {}, {}, set()
    connection = snapshot._connection
    for raw in record_event_rows(snapshot, fetch_events, limit):
        snapshot.require_active()
        event = parse_event(raw)
        metadata = parse_metadata(event)
        record_id, version_id, object_id, revision, *_ = metadata
        if version_id in versions:
            if versions[version_id] != metadata:
                raise CoreStorageUnavailable("Backup record version ownership is ambiguous.")
            continue
        if (record_id, revision) in revisions or len(versions) >= limit:
            raise CoreStorageUnavailable("Backup record version is ambiguous or exceeds its limit.")
        versions[version_id] = metadata
        revisions[record_id, revision] = metadata
        root, root_fact = fetch_brane(branes, events, record_id, event.sequence)
        version, version_fact = fetch_brane(branes, events, version_id, event.sequence)
        if (
            root.id == version.id
            or root.brane_type == version.brane_type
            or root_fact.sequence >= version_fact.sequence
            or version_fact.actor_id != event.actor_id
        ):
            raise CoreStorageUnavailable("Backup record version provenance differs.")
        if record_id not in owners:
            row = fetch_owner_row(connection, record_id)
            if row is None:
                raise CoreStorageUnavailable("Backup record content has no private owner.")
            owner = ResourceOwnership(**dict(row))
            ownership.require_private_scope(
                PrincipalScope(owner.principal_id, owner.private_space_id)
            )
            ownership._require_ownership_fact(owner)
            owners.add(record_id)
        version_relation = fetch_relation(
            connection,
            relations,
            events,
            (
                RelationParticipant("record", RelationTargetType.BRANE, record_id, 1),
                RelationParticipant("version", RelationTargetType.BRANE, version_id, 2),
            ),
            event,
            version_fact.sequence,
        )
        content_relation = fetch_relation(
            connection,
            relations,
            events,
            (
                RelationParticipant("version", RelationTargetType.BRANE, version_id, 1),
                RelationParticipant("content", RelationTargetType.OBJECT, object_id, 2),
            ),
            event,
            version_fact.sequence,
        )
        if version_relation.relation_type == content_relation.relation_type:
            raise CoreStorageUnavailable("Backup record relation roles are ambiguous.")
        verify_document(snapshot, content_store, version_id, object_id)
        result[content_relation.id] = (record_id, object_id)
    projected = fetch_projected_rows(connection, limit + 1)
    if len(projected) > limit or any(
        versions.get(row["current_version_brane_id"]) != tuple(row[key] for key in _PROJECTED_KEYS)
        for row in projected
    ):
        raise CoreStorageUnavailable("Backup record projection lacks its canonical content graph.")
    snapshot.require_active()
    return result
