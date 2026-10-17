"""Bounded pgvector HNSW nomination under the caller's selected-DB snapshot."""

from contextlib import contextmanager

from psycopg import sql

from branespace.data_layer.postgresql.models.native_vector_catalog import inspect_index
from branespace.data_layer.postgresql.models.native_vector_layout import (
    INDEX_DIGEST,
    INDEX_KIND,
    index_name,
    layout_name,
    object_lock_key,
    to_native,
)
from branespace.data_layer.postgresql.models.native_vector_publication import prepared_journal
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.ports.relevance.message_vectors import (
    MessageVectorCandidate,
    MessageVectorStorageError,
)


def search_candidates(connection, transactions, request, record):
    if (
        record.ranking_descriptor.index_kind_id != INDEX_KIND
        or record.ranking_descriptor.index_kind_digest != INDEX_DIGEST
    ):
        raise MessageVectorStorageError("Selected native vector index recipe is unsupported.")
    namespace = connection.execute("SELECT current_schema() AS name").fetchone()["name"]
    job_id = request.generation.job_id
    # Transaction custody persists through result validation and releases with
    # the existing snapshot. It neither commits nor opens another database.
    if not connection.execute(
        "SELECT pg_try_advisory_xact_lock_shared(hashtextextended(%s,0)) AS acquired",
        (object_lock_key(namespace, job_id),),
    ).fetchone()["acquired"]:
        raise MessageVectorStorageError("Native vector index maintenance is in progress.")
    journal = prepared_journal(connection, transactions, record, request.vector_space)
    index = journal.read("index")
    if (
        index is None
        or index["completion_event_id"] is None
        or not inspect_index(connection, journal.request)
    ):
        raise MessageVectorStorageError("Native vector index construction has not settled.")
    statement = candidate_sql(job_id, journal.facts["extension_schema"])
    parameters = (to_native(request.query_f32le), request.limit)
    with query_settings(connection):
        require_native_plan(connection, statement, parameters, job_id)
        values = connection.execute(statement, parameters).fetchall()
    if len(values) > request.limit or len({v["message_id"] for v in values}) != len(values):
        raise MessageVectorStorageError("Native vector nomination exceeded its bound.")
    return tuple(
        MessageVectorCandidate(v["message_id"], ObjectId(v["content_object_id"])) for v in values
    )


def candidate_sql(job_id, extension_schema):
    # Current source eligibility is checked before the result bound. Iterative
    # HNSW scanning may return fewer candidates when its explicit work cap ends.
    return sql.SQL(
        "SELECT v.message_id,(SELECT m.content_object_id FROM relevance_vector_message_versions m "
        "WHERE m.message_id=v.message_id) AS content_object_id FROM {} v "
        "WHERE EXISTS (SELECT 1 FROM conversation_relevance_messages s "
        "JOIN relevance_vector_message_versions m ON m.message_id=s.message_id "
        "AND m.content_object_id=s.content_object_id WHERE s.message_id=v.message_id "
        "AND s.eligible OFFSET 0) "
        "ORDER BY v.vector_data OPERATOR({}.<=>) %s::real[]::{}.vector LIMIT %s"
    ).format(
        sql.Identifier(layout_name(job_id)),
        sql.Identifier(extension_schema),
        sql.Identifier(extension_schema),
    )


@contextmanager
def query_settings(connection):
    # Savepoint rollback restores all planner/index settings without disturbing
    # the caller's snapshot or leaking tuning into subsequent storage operations.
    connection.execute("SAVEPOINT native_vector_query")
    try:
        connection.execute("SET LOCAL enable_seqscan=off")
        connection.execute("SET LOCAL plan_cache_mode=force_custom_plan")
        connection.execute("SET LOCAL hnsw.ef_search=64")
        connection.execute("SET LOCAL hnsw.iterative_scan='strict_order'")
        connection.execute("SET LOCAL hnsw.max_scan_tuples=20000")
        connection.execute("SET LOCAL hnsw.scan_mem_multiplier=1")
        connection.execute("SET LOCAL work_mem='4MB'")
        yield
    finally:
        connection.execute("ROLLBACK TO SAVEPOINT native_vector_query")
        connection.execute("RELEASE SAVEPOINT native_vector_query")


def require_native_plan(connection, statement, parameters, job_id):
    plan = connection.execute(sql.SQL("EXPLAIN (FORMAT JSON) ") + statement, parameters).fetchone()[
        "QUERY PLAN"
    ][0]["Plan"]
    # The source check remains a correlated filter (OFFSET 0 prevents conversion
    # to a hash semi-join). The bound must directly drive an ordered HNSW scan.
    children = plan.get("Plans", ())
    native = children[0] if plan.get("Node Type") == "Limit" and children else {}
    if (
        native.get("Node Type") != "Index Scan"
        or native.get("Index Name") != index_name(job_id)
        or native.get("Relation Name") != layout_name(job_id)
        or not native.get("Order By")
    ):
        raise MessageVectorStorageError(
            "The native vector query did not select its bounded, ordered HNSW index."
        )
