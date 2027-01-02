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
from branespace.data_layer.sqlserver.database.statements import row as native_row
from branespace.data_layer.sqlserver.database.statements import rows as native_rows
from branespace.data_layer.sqlserver.substrate.events import _event


def _relation(connection, relations, events, participants, fact, after):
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
        relation_query_bindings(participants),
    )
    return verify_backup_relation(relations, events, rows, participants, fact, after)


def _require_database_document(snapshot, content_store, version_id, object_id):
    reference = native_row(
        snapshot._connection,
        "SELECT schema_id FROM structured_content_references WHERE brane_id=%(1)s AND object_id=%(2)s",
        (version_id, object_id),
    )
    verify_backup_database_document(content_store, reference, version_id, object_id)


def _record_events(connection, after, size):
    return native_rows(
        connection,
        "SELECT * FROM events WHERE source='kernel.domain_records' AND sequence > %(1)s "
        "ORDER BY sequence OFFSET 0 ROWS FETCH NEXT %(2)s ROWS ONLY",
        (after, size),
    )


def capture_record_object_relations(
    snapshot, *, branes, events, relations, ownership, content_store, limit
):
    snapshot.require_active()

    def fetch_owner_row(connection, record_id):
        return native_row(
            connection,
            "SELECT * FROM resource_ownerships WHERE resource_id=%(1)s",
            (record_id,),
        )

    def fetch_projected_rows(connection, max_rows):
        return native_rows(
            connection,
            (
                "SELECT record_id,current_version_brane_id,content_object_id,revision,declaring"
                "_plugin_id,record_type_id,declaration_digest FROM "
                "plugin_domain_record_current ORDER BY record_id OFFSET 0 ROWS FETCH NEXT "
                "%(1)s ROWS ONLY"
            ),
            (max_rows,),
        )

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
