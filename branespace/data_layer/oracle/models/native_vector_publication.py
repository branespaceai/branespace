"""Publish the derived native layout in the same writer as its referenced vectors."""

from branespace.data_layer.oracle.database.statements import execute, row, rows
from branespace.data_layer.oracle.models.native_vector_journal import LayoutJournal
from branespace.data_layer.oracle.models.native_vector_layout import (
    INDEX_DIGEST,
    INDEX_KIND,
    layout_name,
)
from branespace.data_layer.oracle.models.native_vector_values import from_native
from branespace.data_layer.oracle.substrate.events import OracleEventStore
from branespace.kernel.ports.relevance.message_vectors import MessageVectorStorageError
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutRequest


def publish_layout(connection, transactions, *, record, vector_space, vectors):
    """No DDL, training, model calls or promotion. The caller owns its savepoint."""
    if record.ranking_descriptor.index_kind_id != INDEX_KIND:
        return
    transactions.require_writable(connection)
    if record.ranking_descriptor.index_kind_digest != INDEX_DIGEST:
        raise MessageVectorStorageError("Native vector index recipe differs.")
    prepared_journal(connection, transactions, record, vector_space)
    table = layout_name(record.job_id)
    parameters = {"job": record.job_id, **{f"m{i}": v.message_id for i, v in enumerate(vectors)}}
    markers = ",".join(":m" + str(i) for i in range(len(vectors)))
    existing = rows(
        connection,
        f'SELECT message_id,vector_data FROM "{table}" '
        f"WHERE job_id=:job AND message_id IN ({markers})",
        parameters,
    )
    # Compare the native bytes with the already-validated publication values;
    # Oracle must not silently round/truncate or retain a stale derived row.
    expected = {vector.message_id: vector.vector_f32le for vector in vectors}
    if any(from_native(item["vector_data"]) != expected[item["message_id"]] for item in existing):
        raise MessageVectorStorageError("Native vector layout content conflicts.")
    execute(
        connection,
        f'INSERT INTO "{table}" (job_id,message_id,vector_data) '
        "SELECT v.job_id,v.message_id,v.vector_data FROM relevance_message_vectors v "
        f"WHERE v.job_id=:job AND v.message_id IN ({markers}) "
        f'AND NOT EXISTS (SELECT 1 FROM "{table}" d '
        "WHERE d.job_id=v.job_id AND d.message_id=v.message_id)",
        parameters,
    )


def prepared_journal(connection, transactions, record, vector_space):
    retained = row(
        connection,
        "SELECT intent_event_id FROM relevance_native_vector_steps WHERE job_id=:job AND step='table'",
        {"job": record.job_id},
    )
    event = (
        None
        if retained is None
        else OracleEventStore(connection, transactions).get_event(retained["intent_event_id"])
    )
    if event is None:
        raise MessageVectorStorageError("Native vector layout is not prepared.")
    facts = {
        key: value for key, value in event.payload.items() if key not in {"request_digest", "step"}
    }
    if (
        facts.get("job_id") != record.job_id
        or facts.get("authorization_digest") != record.authorization_digest
        or facts.get("vector_space") != vector_space.payload
    ):
        raise MessageVectorStorageError("Native vector preparation differs from publication.")
    request = NativeVectorLayoutRequest(
        record.job_id, record.authorization_digest, record.acquisition_generation, vector_space
    )
    journal = LayoutJournal(connection, transactions, request, facts)
    table, grant = journal.read("table"), journal.read("grant")
    if any(step is None or step["completion_event_id"] is None for step in (table, grant)):
        raise MessageVectorStorageError("Native vector preparation has not settled.")
    return journal
