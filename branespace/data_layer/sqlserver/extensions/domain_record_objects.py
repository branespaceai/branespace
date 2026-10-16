"""Native backup custody of historical Core-owned record content, without plugin code."""

import json

from branespace.data_layer.sqlserver.database.statements import row as native_row
from branespace.data_layer.sqlserver.database.statements import rows as native_rows
from branespace.data_layer.sqlserver.substrate.events import _event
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


def _metadata(event):
    values = event.payload
    if (
        set(values) != _FACT_KEYS
        or type(values["schema_version"]) is not int
        or values["schema_version"] != 1
        or (event.source != "kernel.domain_records")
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
        or (not digest.startswith("sha256:"))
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


def _brane(branes, events, identity, before):
    brane = branes.get_brane(identity)
    fact = None if brane is None else events.get_event(brane.source_event_id)
    if brane is None:
        raise CoreStorageUnavailable("Backup record has no canonical brane.")
    require_brane_fact(brane, fact, brane_type=brane.brane_type)
    if fact.sequence >= before:
        raise CoreStorageUnavailable("Backup record brane follows its lifecycle fact.")
    return (brane, fact)


def _relation(connection, relations, events, participants, fact, after):
    """Find one exact canonical relation, without trusting a current manifest's type names."""
    left, right = participants
    rows = native_rows(
        connection,
        (
            "SELECT r.id FROM relations r JOIN relation_participants a ON "
            "a.relation_id=r.id JOIN relation_participants b ON b.relation_id=r.id WHERE "
            "a.role=%(1)s AND a.target_type=%(2)s AND a.target_id=%(3)s AND "
            "a.position=%(4)s AND b.role=%(5)s AND b.target_type=%(6)s AND "
            "b.target_id=%(7)s AND b.position=%(8)s ORDER BY r.id OFFSET 0 ROWS FETCH NEXT "
            "2 ROWS ONLY"
        ),
        (
            left.role,
            left.target_type.value,
            left.target_id,
            left.position,
            right.role,
            right.target_type.value,
            right.target_id,
            right.position,
        ),
    )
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


def _require_database_document(snapshot, content_store, version_id, object_id):
    """Verify historical bytes without loading current plugin code or a file store."""
    reference = native_row(
        snapshot._connection,
        "SELECT schema_id FROM structured_content_references WHERE brane_id=%(1)s AND object_id=%(2)s",
        (version_id, object_id),
    )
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


def capture_record_object_relations(
    snapshot, *, branes, events, relations, ownership, content_store, limit
):
    """Return only proven content-relation IDs -> (private root, content digest).

    Host-owned lifecycle facts attest these exact identities. Active declarations,
    current display projections and object filenames cannot authorize new bytes.
    This checks custody, not historical document schemas or plugin execution.
    """
    snapshot.require_active()
    connection = snapshot._connection
    rows = native_rows(
        connection,
        (
            "SELECT * FROM events WHERE source='kernel.domain_records' ORDER BY sequence "
            "OFFSET 0 ROWS FETCH NEXT %(1)s ROWS ONLY"
        ),
        (2 * limit + 1,),
    )
    if len(rows) > 2 * limit:
        raise CoreStorageUnavailable("Backup exceeds its record provenance limit.")
    result, versions, revisions, owners = ({}, {}, {}, set())
    for raw in rows:
        snapshot.require_active()
        event = _event(raw)
        metadata = _metadata(event)
        record_id, version_id, object_id, revision, *_ = metadata
        if version_id in versions:
            if versions[version_id] != metadata:
                raise CoreStorageUnavailable("Backup record version ownership is ambiguous.")
            continue
        if (record_id, revision) in revisions or len(versions) >= limit:
            raise CoreStorageUnavailable("Backup record version is ambiguous or exceeds its limit.")
        versions[version_id] = metadata
        revisions[record_id, revision] = metadata
        root, root_fact = _brane(branes, events, record_id, event.sequence)
        version, version_fact = _brane(branes, events, version_id, event.sequence)
        if (
            root.id == version.id
            or root.brane_type == version.brane_type
            or root_fact.sequence >= version_fact.sequence
            or (version_fact.actor_id != event.actor_id)
        ):
            raise CoreStorageUnavailable("Backup record version provenance differs.")
        if record_id not in owners:
            row = native_row(
                connection,
                "SELECT * FROM resource_ownerships WHERE resource_id=%(1)s",
                (record_id,),
            )
            if row is None:
                raise CoreStorageUnavailable("Backup record content has no private owner.")
            owner = ResourceOwnership(**dict(row))
            ownership.require_private_scope(
                PrincipalScope(owner.principal_id, owner.private_space_id)
            )
            ownership._require_ownership_fact(owner)
            owners.add(record_id)
        version_relation = _relation(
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
        content_relation = _relation(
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
        _require_database_document(snapshot, content_store, version_id, object_id)
        result[content_relation.id] = (record_id, object_id)
    projected = native_rows(
        connection,
        (
            "SELECT record_id,current_version_brane_id,content_object_id,revision,declaring"
            "_plugin_id,record_type_id,declaration_digest FROM "
            "plugin_domain_record_current ORDER BY record_id OFFSET 0 ROWS FETCH NEXT "
            "%(1)s ROWS ONLY"
        ),
        (limit + 1,),
    )
    if len(projected) > limit or any(
        versions.get(row["current_version_brane_id"])
        != tuple(
            row[key]
            for key in (
                "record_id",
                "current_version_brane_id",
                "content_object_id",
                "revision",
                "declaring_plugin_id",
                "record_type_id",
                "declaration_digest",
            )
        )
        for row in projected
    ):
        raise CoreStorageUnavailable("Backup record projection lacks its canonical content graph.")
    snapshot.require_active()
    return result
