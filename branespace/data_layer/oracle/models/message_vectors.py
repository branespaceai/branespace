"""Native message-vector persistence in the selected session's transaction.

These bounded storage methods have no model, ranking, promotion or grant logic.
"""

from array import array

from oracledb import DB_TYPE_VECTOR

from branespace.data_layer.oracle.database.statements import execute, row, rows
from branespace.data_layer.oracle.models.native_vector_layout import (
    INDEX_CAPABILITY,
    admitted_index_version,
)
from branespace.data_layer.oracle.models.native_vector_publication import publish_layout
from branespace.data_layer.oracle.models.native_vector_query import search_candidates
from branespace.data_layer.oracle.models.native_vector_values import from_native as _vector_bytes
from branespace.data_layer.oracle.models.native_vector_values import to_native as _native_vector
from branespace.data_layer.oracle.runtime.personal import _require_personal_namespace
from branespace.data_layer.relevance_vectors.records import (
    SPACE_COLUMNS,
    candidate_vectors_from_rows,
    lexical_document_from_row,
    lexical_terms_from_rows,
    message_from_row,
    require_candidates,
    require_native_search,
    require_page,
    require_publication,
    space_from_row,
    space_values,
)
from branespace.kernel.ports.relevance.message_vectors import (
    MessageVectorSearch,
    MessageVectorStorageError,
)


class OracleMessageVectorStore:
    def __init__(self, connection, transactions, *, coordination, generations, require_readable):
        self._connection, self._transactions = connection, transactions
        self._coordination, self._require_readable = coordination, require_readable
        self._generations = generations

    def native_index_capabilities(self):
        self._require_readable()
        _require_personal_namespace(self._connection)
        return (INDEX_CAPABILITY,) if admitted_index_version(self._connection.version) else ()

    def search_native(self, request):
        self._require_readable()
        if type(request) is not MessageVectorSearch:
            raise MessageVectorStorageError("Native message vector search is invalid.")
        record = self._coordination.get(request.generation.job_id)
        publication = self._generations.get(job_id=request.generation.job_id)
        require_native_search(request, record, publication)
        if self._coordination.get_promoted_for_route(record.maintenance_route_digest) != record:
            raise MessageVectorStorageError(
                "Selected message vector generation is no longer current."
            )
        return search_candidates(self._connection, self._transactions, request, record)

    def publish(self, *, job_id, vector_space, vectors, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        record = self._coordination.get(job_id)
        require_publication(job_id, vector_space, vectors, record)
        with self._atomic():
            self._retain_generation(job_id, vector_space)
            # Read all source and existing vector facts in one bounded query.
            # No message body or physical file is materialized.
            markers = ",".join(":" + str(i) for i in range(2, len(vectors) + 2))
            source_rows = self._rows(
                "SELECT s.message_id,s.content_object_id,m.content_object_id AS stored_content_id,"
                "v.vector_data FROM conversation_relevance_messages s "
                "JOIN structured_content_references r ON r.brane_id=s.message_id "
                "AND r.object_id=s.content_object_id "
                "LEFT JOIN relevance_vector_message_versions m ON m.message_id=s.message_id "
                "LEFT JOIN relevance_message_vectors v ON v.message_id=s.message_id "
                "AND v.job_id=:1 WHERE s.eligible=1 AND s.message_id IN (" + markers + ")",
                (job_id, *(item.message_id for item in vectors)),
            )
            sources = {item["message_id"]: item for item in source_rows}
            if {key: row["content_object_id"] for key, row in sources.items()} != {
                item.message_id: item.content_object_id.value for item in vectors
            }:
                raise MessageVectorStorageError("Exact eligible message content is unavailable.")
            self._retain_vectors(job_id, vectors, sources)
            publish_layout(
                self._connection,
                self._transactions,
                record=record,
                vector_space=vector_space,
                vectors=vectors,
            )

    def _retain_generation(self, job_id, vector_space):
        existing = self._row(
            "SELECT * FROM relevance_text_vector_spaces WHERE space_digest=:1",
            (vector_space.digest,),
        )
        if existing is None:
            self._execute(
                "INSERT INTO relevance_text_vector_spaces (space_digest,"
                + ",".join(SPACE_COLUMNS)
                + ") VALUES (:1,:2,:3,:4,:5,:6,:7,:8,:9,:10,:11)",
                space_values(vector_space),
            )
        elif space_from_row(existing) != vector_space:
            raise MessageVectorStorageError("Stored vector space conflicts.")
        existing = self._row(
            "SELECT space_digest FROM relevance_message_vector_generations WHERE job_id=:1",
            (job_id,),
        )
        if existing is None:
            self._execute(
                "INSERT INTO relevance_message_vector_generations(job_id,space_digest) VALUES (:1,:2)",
                (job_id, vector_space.digest),
            )
        elif existing["space_digest"] != vector_space.digest:
            raise MessageVectorStorageError("Message vector generation conflicts.")

    def _retain_vectors(self, job_id, vectors, sources):
        versions, publications, terms = [], [], []
        existing_terms = self._read_terms(job_id, tuple(item.message_id for item in vectors))
        for item in vectors:
            existing = sources[item.message_id]
            if existing["stored_content_id"] is None:
                versions.append((item.message_id, item.content_object_id.value))
            elif existing["stored_content_id"] != item.content_object_id.value:
                raise MessageVectorStorageError("Message vector source version conflicts.")
            if existing["vector_data"] is None:
                publications.append((job_id, item.message_id, _native_vector(item.vector_f32le)))
                terms.extend(
                    (job_id, item.message_id, term.token, term.count) for term in item.lexical_terms
                )
            elif _vector_bytes(existing["vector_data"]) != item.vector_f32le:
                raise MessageVectorStorageError("Message vector bytes conflict.")
            elif existing_terms.get(item.message_id, ()) != item.lexical_terms:
                raise MessageVectorStorageError("Message lexical terms conflict.")
        self._execute_many(
            "INSERT INTO relevance_vector_message_versions(message_id,content_object_id) VALUES (:1,:2)",
            versions,
        )
        self._execute_many(
            "INSERT INTO relevance_message_vectors(job_id,message_id,vector_data) VALUES (:1,:2,:3)",
            publications,
        )
        self._execute_many(
            "INSERT INTO relevance_message_lexical_terms(job_id,message_id,token,term_count) VALUES (:1,:2,:3,:4)",
            terms,
        )

    def _read_terms(self, job_id, message_ids):
        if not message_ids:
            return {}
        markers = ",".join(":" + str(i) for i in range(2, len(message_ids) + 2))
        return lexical_terms_from_rows(
            self._rows(
                "SELECT message_id,token,term_count FROM relevance_message_lexical_terms "
                "WHERE job_id=:1 AND message_id IN ("
                + markers
                + ")"
                + " ORDER BY message_id,token OFFSET 0 ROWS FETCH NEXT 65537 ROWS ONLY",
                (job_id, *message_ids),
            )
        )

    def count(self, *, job_id):
        self._require_readable()
        require_page(job_id, None, 1)
        result = self._row(
            "SELECT COUNT(*) AS vector_count FROM relevance_message_vectors v "
            "JOIN relevance_vector_message_versions m ON m.message_id=v.message_id "
            "JOIN conversation_relevance_messages s ON s.message_id=m.message_id "
            "AND s.content_object_id=m.content_object_id "
            "WHERE v.job_id=:1 AND s.eligible=1",
            (job_id,),
        )
        return result["vector_count"]

    def read_candidates(self, *, job_id, vector_space, candidates):
        self._require_readable()
        require_candidates(job_id, vector_space, candidates)
        if not candidates:
            return ()
        descriptor = self._row(
            "SELECT s.* FROM relevance_text_vector_spaces s "
            "JOIN relevance_message_vector_generations g ON g.space_digest=s.space_digest WHERE g.job_id=:1",
            (job_id,),
        )
        if descriptor is None or space_from_row(descriptor) != vector_space:
            raise MessageVectorStorageError(
                "Exact message vector generation or space is unavailable."
            )
        markers = ",".join(":" + str(i) for i in range(2, len(candidates) + 2))
        values = self._rows(
            "SELECT v.message_id,m.content_object_id,v.vector_data FROM relevance_message_vectors v "
            "JOIN relevance_vector_message_versions m ON m.message_id=v.message_id "
            "JOIN conversation_relevance_messages s ON s.message_id=m.message_id "
            "AND s.content_object_id=m.content_object_id WHERE v.job_id=:1 AND s.eligible=1 "
            "AND v.message_id IN (" + markers + ")",
            (job_id, *(item.message_id for item in candidates)),
        )
        terms = self._read_terms(job_id, tuple(item["message_id"] for item in values))
        values = tuple(
            {**item, "vector_data": _vector_bytes(item["vector_data"])} for item in values
        )
        return candidate_vectors_from_rows(candidates, vector_space, values, terms)

    def read_lexical_page(self, *, job_id, after_message_id=None, limit=32):
        self._require_readable()
        require_page(job_id, after_message_id, limit)
        descriptor = self._row(
            "SELECT s.* FROM relevance_text_vector_spaces s "
            "JOIN relevance_message_vector_generations g ON g.space_digest=s.space_digest WHERE g.job_id=:1",
            (job_id,),
        )
        if descriptor is None:
            raise MessageVectorStorageError("Message vector generation is unavailable.")
        comparison = ">=" if after_message_id is None else ">"
        values = self._rows(
            "SELECT v.message_id,m.content_object_id FROM relevance_message_vectors v "
            "JOIN relevance_vector_message_versions m ON m.message_id=v.message_id "
            "JOIN conversation_relevance_messages s ON s.message_id=m.message_id "
            "AND s.content_object_id=m.content_object_id WHERE v.job_id=:1 AND s.eligible=1 "
            "AND v.message_id"
            + comparison
            + ":2 ORDER BY v.message_id OFFSET 0 ROWS FETCH NEXT :3 ROWS ONLY",
            (job_id, after_message_id or "00000000-0000-0000-0000-000000000000", limit),
        )
        terms = self._read_terms(job_id, tuple(item["message_id"] for item in values))
        return tuple(
            lexical_document_from_row(item, terms.get(item["message_id"], ())) for item in values
        )

    def read_page(self, *, job_id, after_message_id=None, limit=32):
        self._require_readable()
        require_page(job_id, after_message_id, limit)
        descriptor = self._row(
            "SELECT s.* FROM relevance_text_vector_spaces s "
            "JOIN relevance_message_vector_generations g ON g.space_digest=s.space_digest WHERE g.job_id=:1",
            (job_id,),
        )
        if descriptor is None:
            raise MessageVectorStorageError("Message vector generation is unavailable.")
        vector_space = space_from_row(descriptor)
        comparison = ">=" if after_message_id is None else ">"
        values = self._rows(
            "SELECT v.message_id,m.content_object_id,v.vector_data FROM relevance_message_vectors v "
            "JOIN relevance_vector_message_versions m ON m.message_id=v.message_id "
            "JOIN conversation_relevance_messages s ON s.message_id=m.message_id "
            "AND s.content_object_id=m.content_object_id WHERE v.job_id=:1 AND s.eligible=1 "
            "AND v.message_id"
            + comparison
            + ":2 ORDER BY v.message_id OFFSET 0 ROWS FETCH NEXT :3 ROWS ONLY",
            (job_id, after_message_id or "00000000-0000-0000-0000-000000000000", limit),
        )
        terms = self._read_terms(job_id, tuple(item["message_id"] for item in values))
        return tuple(
            message_from_row(
                {**item, "vector_data": _vector_bytes(item["vector_data"])},
                vector_space,
                terms.get(item["message_id"], ()),
            )
            for item in values
        )

    def _row(self, statement, parameters):
        return row(self._connection, statement, parameters)

    def _rows(self, statement, parameters):
        return rows(self._connection, statement, parameters)

    def _execute(self, statement, parameters=None):
        execute(self._connection, statement, parameters)

    def _execute_many(self, statement, values):
        if values:
            # Bind native float32 vectors directly, including the maximum-width
            # batch. No intermediate JSON, LOB or model-dependent schema is used.
            with self._connection.cursor() as cursor:
                cursor.setinputsizes(
                    *(DB_TYPE_VECTOR if type(value) is array else None for value in values[0])
                )
                cursor.executemany(statement, values)

    def _atomic(self):
        return self._transactions.savepoint()
