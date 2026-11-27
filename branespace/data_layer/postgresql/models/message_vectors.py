"""Native message-vector persistence in the selected session's transaction.

These bounded storage methods have no model, ranking, promotion or grant logic.
"""

from contextlib import contextmanager

from branespace.data_layer.common.relevance.vectors.commands import vector_publication
from branespace.data_layer.common.relevance.vectors.generation_records import record_from_row
from branespace.data_layer.common.relevance.vectors.records import (
    candidate_vectors_from_rows,
    lexical_document_from_row,
    lexical_terms_from_rows,
    message_from_row,
    require_candidates,
    require_facet_page,
    require_native_search,
    require_page,
    require_publication,
    space_from_row,
)
from branespace.data_layer.postgresql.models.artifacts import PostgreSQLVectorArtifacts
from branespace.data_layer.postgresql.models.native_vector_catalog import extension_profile
from branespace.data_layer.postgresql.models.native_vector_layout import INDEX_CAPABILITY
from branespace.data_layer.postgresql.models.native_vector_publication import publish_layout
from branespace.data_layer.postgresql.models.native_vector_query import search_candidates
from branespace.data_layer.postgresql.runtime.personal import _require_personal_namespace
from branespace.kernel.ports.relevance.message_vectors import (
    MessageVectorSearch,
    MessageVectorStorageError,
)


class PostgreSQLMessageVectorStore:
    def __init__(self, connection, transactions, *, coordination, require_readable):
        self._connection, self._transactions = connection, transactions
        self._coordination, self._require_readable = coordination, require_readable
        self._artifacts = PostgreSQLVectorArtifacts(connection)

    def native_index_capabilities(self):
        self._require_readable()
        if self._connection.execute(
            "SELECT to_regclass('managed_namespace_history') AS name"
        ).fetchone()["name"]:
            return ()
        return (INDEX_CAPABILITY,) if extension_profile(self._connection, required=False) else ()

    def search_native(self, request):
        self._require_readable()
        _require_personal_namespace(self._connection)
        if type(request) is not MessageVectorSearch:
            raise MessageVectorStorageError("Native message vector search is invalid.")
        record = self._coordination.get(request.generation.job_id)
        publication = record_from_row(
            self._row(
                "SELECT * FROM relevance_projection_generations WHERE job_id=%s",
                (request.generation.job_id,),
            )
        )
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
        with vector_publication(self, scope), self._atomic():
            self._retain_generation(job_id, vector_space)
            # Read exact current source/version facts in one bounded query.
            # No message body or physical file is materialized.
            markers = ",".join("%s" for _ in vectors)
            source_rows = self._rows(
                "SELECT s.message_id,s.content_object_id,m.content_object_id AS stored_content_id "
                "FROM conversation_relevance_messages s "
                "JOIN structured_content_references r ON r.brane_id=s.message_id "
                "AND r.object_id=s.content_object_id "
                "LEFT JOIN relevance_vector_message_versions m ON m.message_id=s.message_id "
                "WHERE s.eligible=TRUE AND s.message_id IN (" + markers + ")",
                tuple(item.message_id for item in vectors),
            )
            sources = {item["message_id"]: item for item in source_rows}
            if {key: row["content_object_id"] for key, row in sources.items()} != {
                item.message_id: item.content_object_id.value for item in vectors
            }:
                raise MessageVectorStorageError("Exact eligible message content is unavailable.")
            self._retain_vectors(record, vector_space, vectors, sources)
            publish_layout(
                self._connection,
                self._transactions,
                record=record,
                vector_space=vector_space,
                vectors=vectors,
            )

    def _retain_generation(self, job_id, vector_space):
        self._artifacts.retain_generation(job_id, vector_space)

    def _retain_vectors(self, record, vector_space, vectors, sources):
        versions = []
        for item in vectors:
            existing = sources[item.message_id]
            if existing["stored_content_id"] is None:
                versions.append((item.message_id, item.content_object_id.value))
            elif existing["stored_content_id"] != item.content_object_id.value:
                raise MessageVectorStorageError("Message vector source version conflicts.")
        self._execute_many(
            "INSERT INTO relevance_vector_message_versions(message_id,content_object_id) VALUES (%s,%s)",
            tuple(dict.fromkeys(versions)),
        )
        self._artifacts.retain(record, vector_space, vectors)

    def _read_terms(self, job_id, message_ids):
        if not message_ids:
            return {}
        markers = ",".join("%s" for _ in message_ids)
        return lexical_terms_from_rows(
            self._rows(
                "SELECT message_id,token,term_count FROM relevance_message_lexical_terms "
                "WHERE job_id=%s AND message_id IN ("
                + markers
                + ")"
                + " ORDER BY message_id,token LIMIT 65537",
                (job_id, *message_ids),
            )
        )

    def count(self, *, job_id):
        self._require_readable()
        require_page(job_id, None, 1)
        result = self._row(
            "SELECT COUNT(*) AS vector_count,COUNT(*) FILTER (WHERE v.vector_data IS NULL) "
            "AS missing_payloads FROM relevance_message_vectors v "
            "JOIN relevance_vector_message_versions m ON m.message_id=v.message_id "
            "JOIN conversation_relevance_messages s ON s.message_id=m.message_id "
            "AND s.content_object_id=m.content_object_id "
            "WHERE v.job_id=%s AND s.eligible",
            (job_id,),
        )
        if result["missing_payloads"]:
            raise MessageVectorStorageError("Stored vector payload is unavailable.")
        return result["vector_count"]

    def read_candidates(self, *, job_id, vector_space, candidates):
        self._require_readable()
        require_candidates(job_id, vector_space, candidates)
        if not candidates:
            return ()
        descriptor = self._row(
            "SELECT s.* FROM relevance_vector_spaces s "
            "JOIN relevance_vector_generations g ON g.space_digest=s.space_digest WHERE g.job_id=%s",
            (job_id,),
        )
        if descriptor is None or space_from_row(descriptor) != vector_space:
            raise MessageVectorStorageError(
                "Exact message vector generation or space is unavailable."
            )
        markers = ",".join("%s" for _ in candidates)
        values = self._rows(
            "SELECT v.message_id,m.content_object_id,v.vector_data FROM relevance_message_vectors v "
            "JOIN relevance_vector_message_versions m ON m.message_id=v.message_id "
            "JOIN conversation_relevance_messages s ON s.message_id=m.message_id "
            "AND s.content_object_id=m.content_object_id WHERE v.job_id=%s AND s.eligible=TRUE "
            "AND v.facet_id='message.text' "
            "AND v.message_id IN (" + markers + ")",
            (job_id, *(item.message_id for item in candidates)),
        )
        terms = self._read_terms(job_id, tuple(item["message_id"] for item in values))
        return candidate_vectors_from_rows(candidates, vector_space, values, terms)

    def read_lexical_page(self, *, job_id, after_message_id=None, limit=32):
        self._require_readable()
        require_page(job_id, after_message_id, limit)
        descriptor = self._row(
            "SELECT s.* FROM relevance_vector_spaces s "
            "JOIN relevance_vector_generations g ON g.space_digest=s.space_digest WHERE g.job_id=%s",
            (job_id,),
        )
        if descriptor is None:
            raise MessageVectorStorageError("Message vector generation is unavailable.")
        comparison = ">=" if after_message_id is None else ">"
        values = self._rows(
            "SELECT v.message_id,m.content_object_id,v.vector_data IS NULL AS missing_payload "
            "FROM relevance_message_vectors v "
            "JOIN relevance_vector_message_versions m ON m.message_id=v.message_id "
            "JOIN conversation_relevance_messages s ON s.message_id=m.message_id "
            "AND s.content_object_id=m.content_object_id WHERE v.job_id=%s AND s.eligible=TRUE "
            "AND v.facet_id='message.text' "
            "AND v.message_id" + comparison + "%s ORDER BY v.message_id LIMIT %s",
            (job_id, after_message_id or "00000000-0000-0000-0000-000000000000", limit),
        )
        if any(item["missing_payload"] for item in values):
            raise MessageVectorStorageError("Stored vector payload is unavailable.")
        terms = self._read_terms(job_id, tuple(item["message_id"] for item in values))
        return tuple(
            lexical_document_from_row(item, terms.get(item["message_id"], ())) for item in values
        )

    def read_page(self, *, job_id, after_message_id=None, limit=32):
        self._require_readable()
        require_page(job_id, after_message_id, limit)
        descriptor = self._row(
            "SELECT s.* FROM relevance_vector_spaces s "
            "JOIN relevance_vector_generations g ON g.space_digest=s.space_digest WHERE g.job_id=%s",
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
            "AND s.content_object_id=m.content_object_id WHERE v.job_id=%s AND s.eligible=TRUE "
            "AND v.facet_id='message.text' "
            "AND v.message_id" + comparison + "%s ORDER BY v.message_id LIMIT %s",
            (job_id, after_message_id or "00000000-0000-0000-0000-000000000000", limit),
        )
        terms = self._read_terms(job_id, tuple(item["message_id"] for item in values))
        return tuple(
            message_from_row(item, vector_space, terms.get(item["message_id"], ()))
            for item in values
        )

    def read_facet_page(self, *, job_id, after=None, limit=32):
        self._require_readable()
        require_facet_page(job_id, after, limit)
        descriptor = self._row(
            "SELECT s.* FROM relevance_vector_spaces s "
            "JOIN relevance_vector_generations g ON g.space_digest=s.space_digest WHERE g.job_id=%s",
            (job_id,),
        )
        if descriptor is None:
            raise MessageVectorStorageError("Message vector generation is unavailable.")
        space = space_from_row(descriptor)
        cursor = after or ("00000000-0000-0000-0000-000000000000", "")
        values = self._rows(
            "SELECT v.message_id,m.content_object_id,v.vector_data,v.facet_id,"
            "v.facet_digest,v.material_evidence_digest "
            "FROM relevance_message_vectors v "
            "JOIN relevance_vector_message_versions m ON m.message_id=v.message_id "
            "JOIN conversation_relevance_messages s ON s.message_id=m.message_id "
            "AND s.content_object_id=m.content_object_id WHERE v.job_id=%s AND s.eligible=TRUE "
            "AND (v.message_id>%s OR (v.message_id=%s AND v.facet_id>%s)) "
            "ORDER BY v.message_id,v.facet_id LIMIT %s",
            (job_id, cursor[0], cursor[0], cursor[1], limit),
        )
        terms = self._read_terms(
            job_id,
            tuple(item["message_id"] for item in values if item["facet_id"] == "message.text"),
        )
        return tuple(
            message_from_row(
                item,
                space,
                terms.get(item["message_id"], ()) if item["facet_id"] == "message.text" else (),
            )
            for item in values
        )

    def _row(self, statement, parameters):
        return self._connection.execute(statement, parameters).fetchone()

    def _rows(self, statement, parameters):
        return tuple(self._connection.execute(statement, parameters).fetchall())

    def _execute(self, statement, parameters=None):
        self._connection.execute(statement, parameters)

    def _execute_many(self, statement, values):
        if values:
            with self._connection.cursor() as cursor:
                cursor.executemany(statement, values)

    @contextmanager
    def _atomic(self):
        self._execute("SAVEPOINT relevance_message_vector_batch")
        try:
            yield
        except BaseException:
            self._execute("ROLLBACK TO relevance_message_vector_batch")
            self._execute("RELEASE relevance_message_vector_batch")
            raise
        else:
            self._execute("RELEASE relevance_message_vector_batch")
