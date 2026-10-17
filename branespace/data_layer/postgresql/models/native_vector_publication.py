"""Atomic native projection of the selected database's exact message vectors."""

from psycopg import sql

from branespace.data_layer.postgresql.models.native_vector_catalog import extension_profile
from branespace.data_layer.postgresql.models.native_vector_journal import LayoutJournal
from branespace.data_layer.postgresql.models.native_vector_layout import (
    INDEX_DIGEST,
    INDEX_KIND,
    INDEX_RECIPE,
    from_native,
    layout_name,
    to_native,
)
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
from branespace.kernel.ports.relevance.message_vectors import MessageVectorStorageError
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutRequest


def publish_layout(connection, transactions, *, record, vector_space, vectors):
    if record.ranking_descriptor.index_kind_id != INDEX_KIND:
        return
    transactions.require_writable(connection)
    if record.ranking_descriptor.index_kind_digest != INDEX_DIGEST:
        raise MessageVectorStorageError("Native vector index recipe differs.")
    journal = prepared_journal(connection, transactions, record, vector_space)
    table = sql.Identifier(layout_name(record.job_id))
    existing = connection.execute(
        sql.SQL(
            "SELECT message_id,vector_data::real[] AS vector_data FROM {} "
            "WHERE job_id=%s AND message_id=ANY(%s)"
        ).format(table),
        (record.job_id, [v.message_id for v in vectors]),
    ).fetchall()
    expected = {v.message_id: v.vector_f32le for v in vectors}
    if any(from_native(v["vector_data"]) != expected[v["message_id"]] for v in existing):
        raise MessageVectorStorageError("Native vector layout content conflicts.")
    retained = {v["message_id"] for v in existing}
    values = [
        (record.job_id, v.message_id, to_native(v.vector_f32le))
        for v in vectors
        if v.message_id not in retained
    ]
    if values:
        with connection.cursor() as cursor:
            cursor.executemany(
                sql.SQL(
                    "INSERT INTO {}(job_id,message_id,vector_data) VALUES (%s,%s,%s::real[]::{}.vector)"
                ).format(table, sql.Identifier(journal.facts["extension_schema"])),
                values,
            )


def prepared_journal(connection, transactions, record, vector_space):
    retained = connection.execute(
        "SELECT intent_event_id FROM relevance_native_vector_steps WHERE job_id=%s AND step='table'",
        (record.job_id,),
    ).fetchone()
    event = (
        None
        if retained is None
        else PostgreSQLEventStore(connection, transactions).get_event(retained["intent_event_id"])
    )
    if event is None:
        raise MessageVectorStorageError("Native vector layout is not prepared.")
    facts = {k: v for k, v in event.payload.items() if k not in {"request_digest", "step"}}
    extension = extension_profile(connection)
    if (
        facts.get("job_id") != record.job_id
        or facts.get("authorization_digest") != record.authorization_digest
        or facts.get("vector_space") != vector_space.payload
        or facts.get("index_recipe") != INDEX_RECIPE
        or facts.get("extension_schema") != extension["schema"]
        or facts.get("extension_version") != extension["extversion"]
    ):
        raise MessageVectorStorageError("Native vector preparation differs from publication.")
    request = NativeVectorLayoutRequest(
        record.job_id, record.authorization_digest, record.acquisition_generation, vector_space
    )
    journal = LayoutJournal(connection, transactions, request, facts)
    if any(
        s is None or s["completion_event_id"] is None
        for s in (journal.read("table"), journal.read("grant"))
    ):
        raise MessageVectorStorageError("Native vector preparation has not settled.")
    return journal
