"""An exact small message reference returned with another owner’s canonical input read."""

from branespace.kernel.domain.substrate.message_content import MESSAGE_CONTENT_SCHEMA_ID
from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    ObjectStoreIntegrityError,
    verified_structured_content,
)


def message_part(native, message_id, object_id):
    dialect, bind, table = native.dialect, native.bind, native.table
    # Keep an Oracle scalar within its SQL character buffer. Larger objects keep the bounded LOB reader.
    body = (
        "DBMS_LOB.SUBSTR(o.payload_text,1000,1)"
        if dialect == "oracle"
        else "substr(o.payload_text,1,1000)"
        if dialect == "sqlite"
        else "substring(o.payload_text,1,1000)"
    )
    complete = {
        "sqlite": "length(CAST(o.payload_text AS BLOB))<=1000 AND instr(o.payload_text,char(0))=0",
        "oracle": "DBMS_LOB.GETLENGTH(o.payload_text)<=1000",
        "sqlserver": "DATALENGTH(o.payload_text)<=2000 AND LEN(CONCAT(o.payload_text,N'#'))<=1001",
        "postgresql": "octet_length(o.payload_text)<=1000",
        "mysql": "octet_length(o.payload_text)<=1000",
    }[dialect]
    query = (
        f"SELECT r.brane_id,o.size_bytes,{body} AS body FROM {table('structured_content_references')} r "
        f"JOIN {table('structured_content_objects')} o ON o.object_id=r.object_id "
        f"WHERE r.brane_id={bind('cm_brane')} AND r.object_id={bind('cm_object')} AND r.schema_id={bind('cm_schema')} "
        "AND o.size_bytes BETWEEN 0 AND 1000 AND " + complete
    )
    return (
        ("consent_message AS (" + query + ")",),
        (
            "SELECT 'consent_message' AS record_role,brane_id AS record_key,0 AS record_position FROM consent_message",
        ),
        ("cm.size_bytes AS cm_size", "cm.body AS cm_body"),
        (
            "LEFT JOIN consent_message cm ON k.record_role='consent_message' AND cm.brane_id=k.record_key",
        ),
        dict(cm_brane=message_id, cm_object=object_id, cm_schema=MESSAGE_CONTENT_SCHEMA_ID),
    )


def observe_message(records, observations, message_id, object_id):
    rows = [row for row in records if row["record_role"] == "consent_message"]
    if len(rows) != 1 or rows[0]["record_key"] != message_id:
        return
    row = rows[0]
    try:
        value = verified_structured_content(ObjectId(object_id), row["cm_size"], row["cm_body"])
    except ObjectStoreIntegrityError:
        return
    observations.read(
        ("structured_content", (message_id, MESSAGE_CONTENT_SCHEMA_ID, object_id)), lambda: value
    )


def observed_message(store, brane_id, schema_id, object_id, max_bytes):
    from branespace.data_layer.common.transactions.admission_rows import phase_record_observations
    from branespace.data_layer.common.transactions.phase import StorageObservationPhase

    phase = getattr(store._transactions, "_storage_phase", None)
    if (
        type(phase) is not StorageObservationPhase
        or phase.session.structured_content is not store
        or phase.session._connection is not store._connection
        or type(object_id) is not ObjectId
    ):
        return NotImplemented
    records = phase_record_observations(phase)
    if records is None:
        return NotImplemented
    body = records.retained(("structured_content", (brane_id, schema_id, object_id.value)))
    if body is NotImplemented:
        return NotImplemented
    return body if len(body) <= max_bytes else None
