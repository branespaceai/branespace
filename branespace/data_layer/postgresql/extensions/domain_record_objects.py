"""Native backup custody of historical Core-owned record content, without plugin code."""

from branespace.data_layer.common.domain_record_fields.backup_objects import (
    _FACT_KEYS as _FACT_KEYS,
)
from branespace.data_layer.common.domain_record_fields.backup_objects import (
    collect_verified_record_object_relations,
    relation_query_bindings,
    verify_backup_database_document,
    verify_backup_relation,
)
from branespace.data_layer.common.domain_record_fields.backup_objects import (
    record_fact_metadata as _metadata,
)
from branespace.data_layer.common.domain_record_fields.backup_objects import (
    require_backup_brane as _brane,
)
from branespace.data_layer.postgresql.substrate.events import _event


def _relation(connection, relations, events, participants, fact, after):
    rows = connection.execute(
        "SELECT r.id FROM relations r "
        "JOIN relation_participants a ON a.relation_id=r.id "
        "JOIN relation_participants b ON b.relation_id=r.id "
        "WHERE a.role=%s AND a.target_type=%s AND a.target_id=%s AND a.position=%s "
        "AND b.role=%s AND b.target_type=%s AND b.target_id=%s AND b.position=%s "
        "ORDER BY r.id LIMIT 2",
        relation_query_bindings(participants),
    ).fetchall()
    return verify_backup_relation(relations, events, rows, participants, fact, after)


def _require_database_document(snapshot, content_store, version_id, object_id):
    reference = snapshot._connection.execute(
        "SELECT schema_id FROM structured_content_references WHERE brane_id=%s AND object_id=%s",
        (version_id, object_id),
    ).fetchone()
    verify_backup_database_document(content_store, reference, version_id, object_id)


def _record_events(connection, after, size):
    return connection.execute(
        "SELECT * FROM events WHERE source='kernel.domain_records' AND sequence > %s "
        "ORDER BY sequence LIMIT %s",
        (after, size),
    ).fetchall()


def capture_record_object_relations(
    snapshot, *, branes, events, relations, ownership, content_store, limit
):
    snapshot.require_active()

    def fetch_owner_row(connection, record_id):
        return connection.execute(
            "SELECT * FROM resource_ownerships WHERE resource_id=%s",
            (record_id,),
        ).fetchone()

    def fetch_projected_rows(connection, max_rows):
        return connection.execute(
            "SELECT record_id,current_version_brane_id,content_object_id,revision,declaring_plugin_id,"
            "record_type_id,declaration_digest FROM plugin_domain_record_current ORDER BY record_id LIMIT %s",
            (max_rows,),
        ).fetchall()

    return collect_verified_record_object_relations(
        snapshot,
        _record_events,
        parse_event=_event,
        parse_metadata=_metadata,
        fetch_brane=_brane,
        fetch_owner_row=fetch_owner_row,
        fetch_relation=_relation,
        verify_document=_require_database_document,
        fetch_projected_rows=fetch_projected_rows,
        branes=branes,
        events=events,
        relations=relations,
        ownership=ownership,
        content_store=content_store,
        limit=limit,
    )
