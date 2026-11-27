"""Bounded native serving deltas; immutable output custody remains separate."""

from psycopg import sql

from branespace.data_layer.common.relevance.vectors.artifact_values import (
    artifact_value,
)
from branespace.data_layer.postgresql.models.native_vector_catalog import extension_profile
from branespace.data_layer.postgresql.models.native_vector_journal import LayoutJournal
from branespace.data_layer.postgresql.models.native_vector_layout import (
    INDEX_DIGEST,
    INDEX_KIND,
    INDEX_RECIPE,
    from_native,
    layout_name,
    object_lock_key,
    to_native,
)
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
from branespace.kernel.ports.relevance.message_vectors import MessageVectorStorageError
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutRequest


def binding(connection, job_id):
    return connection.execute(
        "SELECT b.job_id,b.scope_digest,b.slot,b.serving_revision,o.origin_job_id,"
        "s.current_job_id,s.serving_revision AS current_revision,s.lineage_id,"
        "s.applied_epoch,s.ready FROM relevance_native_vector_bindings b "
        "JOIN relevance_native_vector_slots o USING(scope_digest,slot) "
        "JOIN relevance_native_vector_slot_state s USING(scope_digest,slot) WHERE b.job_id=%s",
        (job_id,),
    ).fetchone()


def exact_binding(connection, record):
    from branespace.data_layer.postgresql.models.artifacts import PostgreSQLVectorArtifacts

    value = binding(connection, record.job_id)
    if (
        value is None
        or value["scope_digest"] != PostgreSQLVectorArtifacts(connection).coordinates(record)[0]
        or value["current_job_id"] != record.job_id
        or value["current_revision"] != value["serving_revision"]
        or connection.execute(
            "SELECT 1 FROM relevance_projection_retirements WHERE job_id=%s", (record.job_id,)
        ).fetchone()
        is not None
    ):
        raise MessageVectorStorageError("Native serving binding is unavailable.")
    return value


def lock_private_slot(connection, record):
    selected = exact_binding(connection, record)
    namespace = connection.execute("SELECT current_schema() AS name").fetchone()["name"]
    acquired = connection.execute(
        "SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0)) AS acquired",
        (object_lock_key(namespace, selected["scope_digest"] + ":" + str(selected["slot"])),),
    ).fetchone()
    if acquired is None or acquired["acquired"] is not True:
        raise MessageVectorStorageError("Native serving slot is in use.")
    if exact_binding(connection, record) != selected:
        raise MessageVectorStorageError("Native serving binding changed.")
    return selected


def publish_layout(connection, transactions, *, record, vector_space, vectors):
    if record.ranking_descriptor.index_kind_id != INDEX_KIND:
        return
    transactions.require_writable(connection)
    if record.ranking_descriptor.index_kind_digest != INDEX_DIGEST:
        raise MessageVectorStorageError("Native vector index recipe differs.")
    selected = lock_private_slot(connection, record)
    journal = prepared_journal(connection, transactions, record, vector_space)
    table = sql.Identifier(layout_name(selected["origin_job_id"]))
    artifacts = tuple(
        artifact_value(record, vector_space, value, scope_digest=selected["scope_digest"])
        for value in vectors
    )
    existing = connection.execute(
        sql.SQL(
            "SELECT message_id,artifact_digest,vector_data::real[] AS vector_data "
            "FROM {} WHERE message_id=ANY(%s)"
        ).format(table),
        ([value.source_id for value in artifacts],),
    ).fetchall()
    wanted = {value.source_id: value for value in artifacts}
    retained = set()
    for value in existing:
        artifact = wanted[value["message_id"]]
        if value["artifact_digest"] == artifact.artifact_digest and (
            from_native(value["vector_data"]) != artifact.vector_data
        ):
            raise MessageVectorStorageError("Native vector layout content conflicts.")
        if value["artifact_digest"] == artifact.artifact_digest:
            retained.add(value["message_id"])
    # Replacing a source in the private slot is allowed. Exact conflicting
    # publication within this operation was rejected by immutable artifact custody.
    changed = tuple(value for value in artifacts if value.source_id not in retained)
    if changed:
        connection.execute(
            sql.SQL("DELETE FROM {} WHERE message_id=ANY(%s)").format(table),
            ([value.source_id for value in changed],),
        )
        with connection.cursor() as cursor:
            cursor.executemany(
                sql.SQL(
                    "INSERT INTO {}(scope_digest,message_id,artifact_digest,vector_data) "
                    "VALUES (%s,%s,%s,%s::real[]::{}.vector)"
                ).format(table, sql.Identifier(journal.facts["extension_schema"])),
                [
                    (
                        value.scope_digest,
                        value.source_id,
                        value.artifact_digest,
                        to_native(value.vector_data),
                    )
                    for value in changed
                ],
            )
    connection.execute(
        "UPDATE relevance_native_vector_slot_state SET ready=FALSE "
        "WHERE scope_digest=%s AND slot=%s",
        (selected["scope_digest"], selected["slot"]),
    )


def remove_sources(connection, transactions, *, record, source_ids):
    if record.ranking_descriptor.index_kind_id != INDEX_KIND or not source_ids:
        return
    transactions.require_writable(connection)
    selected = lock_private_slot(connection, record)
    connection.execute(
        sql.SQL("DELETE FROM {} WHERE message_id=ANY(%s)").format(
            sql.Identifier(layout_name(selected["origin_job_id"]))
        ),
        (list(source_ids),),
    )
    connection.execute(
        "UPDATE relevance_native_vector_slot_state SET ready=FALSE "
        "WHERE scope_digest=%s AND slot=%s",
        (selected["scope_digest"], selected["slot"]),
    )


def promote_slot(connection, record):
    if record.ranking_descriptor.index_kind_id != INDEX_KIND:
        return
    selected = lock_private_slot(connection, record)
    if not selected["ready"]:
        raise MessageVectorStorageError("Native serving successor is not ready.")
    changed = connection.execute(
        "UPDATE relevance_native_vector_slot_state SET applied_epoch=%s "
        "WHERE scope_digest=%s AND slot=%s AND current_job_id=%s AND serving_revision=%s",
        (
            record.authorization.target_generation.generation,
            selected["scope_digest"],
            selected["slot"],
            record.job_id,
            selected["serving_revision"],
        ),
    ).rowcount
    if changed != 1:
        raise MessageVectorStorageError("Native serving promotion lost its binding.")


def prepared_journal(connection, transactions, record, vector_space):
    selected = exact_binding(connection, record)
    origin = selected["origin_job_id"]
    retained = connection.execute(
        "SELECT intent_event_id FROM relevance_native_vector_steps WHERE job_id=%s AND step='table'",
        (origin,),
    ).fetchone()
    event = (
        None
        if retained is None
        else PostgreSQLEventStore(connection, transactions).get_event(retained["intent_event_id"])
    )
    if event is None:
        raise MessageVectorStorageError("Native vector layout is not prepared.")
    facts = {
        key: value for key, value in event.payload.items() if key not in {"request_digest", "step"}
    }
    extension = extension_profile(connection)
    if (
        facts.get("job_id") != origin
        or facts.get("scope_digest") != selected["scope_digest"]
        or facts.get("slot") != selected["slot"]
        or facts.get("vector_space") != vector_space.payload
        or facts.get("index_recipe") != INDEX_RECIPE
        or facts.get("extension_schema") != extension["schema"]
        or facts.get("extension_version") != extension["extversion"]
    ):
        raise MessageVectorStorageError("Native preparation differs from publication.")
    request = NativeVectorLayoutRequest(
        origin, facts["authorization_digest"], record.acquisition_generation, vector_space
    )
    journal = LayoutJournal(connection, transactions, request, facts)
    if any(
        value is None or value["completion_event_id"] is None
        for value in (journal.read("table"), journal.read("grant"))
    ):
        raise MessageVectorStorageError("Native vector preparation has not settled.")
    return journal
