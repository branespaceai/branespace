"""Read-only native nomination over one exact promoted selected-DB generation."""

from branespace.data_layer.oracle.database.locks import session_lock
from branespace.data_layer.oracle.database.statements import row, rows
from branespace.data_layer.oracle.models.native_vector_indexes import (
    index_name,
    require_index_recipe,
)
from branespace.data_layer.oracle.models.native_vector_layout import (
    INDEX_DIGEST,
    INDEX_KIND,
    INDEX_RECIPE,
    layout_name,
)
from branespace.data_layer.oracle.models.native_vector_publication import prepared_journal
from branespace.data_layer.oracle.models.native_vector_values import to_native
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.ports.relevance.message_vectors import (
    MessageVectorCandidate,
    MessageVectorStorageError,
)


def search_candidates(connection, transactions, request, record):
    job_id = request.generation.job_id
    if (
        record.ranking_descriptor.index_kind_id != INDEX_KIND
        or record.ranking_descriptor.index_kind_digest != INDEX_DIGEST
    ):
        raise MessageVectorStorageError("Selected native vector index recipe is unsupported.")
    namespace = row(connection, "SELECT SYS_CONTEXT('USERENV','CURRENT_SCHEMA') AS name FROM dual")[
        "name"
    ]
    # This lock is shared by readers and excludes the adapter's exact-object
    # maintenance/retirement. It does not commit or replace the caller's snapshot.
    with session_lock(connection, namespace, "vector:" + job_id, shared=True) as custody:
        journal = prepared_journal(connection, transactions, record, request.vector_space)
        index = journal.read("index")
        if index is None or index["completion_event_id"] is None:
            raise MessageVectorStorageError("Native vector index construction has not settled.")
        require_query_index(connection, namespace, job_id)
        values = rows(
            connection,
            candidate_sql(job_id),
            {
                "job": job_id,
                "query_vector": to_native(request.query_f32le),
                "candidate_count": request.limit,
            },
        )
        custody.require_held()
    if len(values) > request.limit or len({item["message_id"] for item in values}) != len(values):
        raise MessageVectorStorageError("Native vector nomination exceeded its bound.")
    return tuple(
        MessageVectorCandidate(item["message_id"], ObjectId(item["content_object_id"]))
        for item in values
    )


def require_query_index(connection, namespace, job_id):
    name, table = index_name(job_id), layout_name(job_id)
    actual = row(
        connection,
        "SELECT table_owner,table_name,index_type,index_subtype,status,visibility,uniqueness,degree "
        "FROM all_indexes WHERE owner=:owner AND index_name=:name",
        {"owner": namespace, "name": name},
    )
    if (
        actual is None
        or {k: v for k, v in actual.items() if k != "degree"}
        != {
            "table_owner": namespace,
            "table_name": table,
            "index_type": "VECTOR",
            "index_subtype": "NEIGHBOR_PARTITIONS_IVF",
            "status": "VALID",
            "visibility": "VISIBLE",
            "uniqueness": "NONUNIQUE",
        }
        or actual["degree"].strip() != "1"
    ):
        raise MessageVectorStorageError("Exact native vector index is unavailable.")
    metadata = row(
        connection,
        "SELECT definition FROM relevance_vector_index_metadata WHERE job_id=:job",
        {"job": job_id},
    )
    if metadata is None:
        raise MessageVectorStorageError("Native vector index metadata is unavailable.")
    require_index_recipe(
        metadata["definition"],
        namespace,
        job_id,
        empty=row(connection, f'SELECT 1 FROM "{table}" FETCH FIRST 1 ROW ONLY') is None,
    )


def candidate_sql(job_id):
    table, index = layout_name(job_id), index_name(job_id)
    # Source eligibility is filtered within native nomination, before its bound.
    # Both table and index names derive from the checked Job, never plugin SQL.
    return (
        f"SELECT /*+ VECTOR_INDEX_TRANSFORM(v {index} PRE_FILTER_WITHOUT_JOIN_BACK) */ "
        f'v.message_id,m.content_object_id FROM "{table}" v '
        "JOIN relevance_vector_message_versions m ON m.message_id=v.message_id "
        "JOIN conversation_relevance_messages s ON s.message_id=m.message_id "
        "AND s.content_object_id=m.content_object_id WHERE v.job_id=:job AND s.eligible=1 "
        "ORDER BY VECTOR_DISTANCE(v.vector_data,:query_vector,COSINE) "
        "FETCH APPROXIMATE FIRST :candidate_count ROWS ONLY "
        f"WITH TARGET ACCURACY {INDEX_RECIPE['target_accuracy']}"
    )
