"""SQLServer record-version vector persistence; SQL never leaves the adapter."""

from branespace.data_layer.relevance_vectors.record_storage import RecordVectorStorage
from branespace.data_layer.relevance_vectors.records import space_from_row
from branespace.kernel.ports.relevance.message_vectors import MessageVectorStorageError


class SQLServerRecordVectorStore(RecordVectorStorage):
    _encode = staticmethod(bytes)
    _decode = staticmethod(bytes)

    def _sources(self, plugin, vectors):
        versions = tuple(sorted({item.source.version_id for item in vectors}))
        markers = ",".join(("%(" + str(i) + ")s") for i in range(2, len(versions) + 2))
        return self._descriptors._rows(
            (
                "SELECT c.current_version_brane_id AS version_id,c.record_id,c.content_object_id, "
                "r.record_id AS stored_record_id,r.content_object_id AS stored_content_id FROM "
                "plugin_domain_record_current c JOIN structured_content_references b ON "
                "b.brane_id=c.current_version_brane_id AND b.object_id=c.content_object_id LEFT JOIN "
                "relevance_vector_record_versions r ON r.version_id=c.current_version_brane_id WHERE "
                "c.declaring_plugin_id=%(1)s AND c.lifecycle_state='active' AND c.current_version_brane_id "
                "IN ("
            )
            + markers
            + ")",
            (plugin, *versions),
        )

    def _existing_facets(self, job_id, vectors):
        digests = tuple(sorted({item.source.facet_declaration_digest for item in vectors}))
        markers = ",".join(("%(" + str(i) + ")s") for i in range(2, len(digests) + 2))
        rows = self._descriptors._rows(
            (
                "SELECT f.*,g.job_id AS member_job_id FROM relevance_vector_facets f LEFT JOIN "
                "relevance_vector_generation_facets g ON g.facet_digest=f.facet_digest AND g.job_id=%(1)s "
                "WHERE f.facet_digest IN ("
            )
            + markers
            + ")",
            (job_id, *digests),
        )
        return {row["facet_digest"]: row for row in rows}

    def _pairs(self, keys):
        return " OR ".join(
            "("
            + "version_id="
            + ("%(" + str(2 + 2 * i) + ")s")
            + " AND facet_digest="
            + ("%(" + str(3 + 2 * i) + ")s")
            + ")"
            for i in range(len(keys))
        )

    def _existing_vectors(self, job_id, vectors):
        keys = tuple(item.source.key for item in vectors)
        return self._descriptors._rows(
            (
                "SELECT version_id,facet_digest,vector_data FROM relevance_record_vectors WHERE "
                "job_id=%(1)s AND ("
            )
            + self._pairs(keys)
            + ")",
            (job_id, *(value for key in keys for value in key)),
        )

    def _term_rows(self, job_id, keys):
        return self._descriptors._rows(
            (
                "SELECT version_id,facet_digest,token,term_count FROM relevance_record_lexical_terms WHERE "
                "job_id=%(1)s AND ("
            )
            + self._pairs(keys)
            + ") ORDER BY version_id,facet_digest,token OFFSET 0 ROWS FETCH NEXT 65537 ROWS ONLY",
            (job_id, *(value for key in keys for value in key)),
        )

    def _insert(self, facets, memberships, versions, vectors, terms):
        for statement, values in (
            (
                (
                    "INSERT INTO relevance_vector_facets(facet_digest,source_plugin_id,facet_id) VALUES "
                    "(%(1)s,%(2)s,%(3)s)"
                ),
                facets,
            ),
            (
                "INSERT INTO relevance_vector_generation_facets(job_id,facet_digest) VALUES (%(1)s,%(2)s)",
                memberships,
            ),
            (
                (
                    "INSERT INTO relevance_vector_record_versions(version_id,record_id,content_object_id) "
                    "VALUES (%(1)s,%(2)s,%(3)s)"
                ),
                versions,
            ),
            (
                (
                    "INSERT INTO relevance_record_vectors(job_id,version_id,facet_digest,vector_data) VALUES "
                    "(%(1)s,%(2)s,%(3)s,%(4)s)"
                ),
                vectors,
            ),
            (
                (
                    "INSERT INTO "
                    "relevance_record_lexical_terms(job_id,version_id,facet_digest,token,term_count) VALUES "
                    "(%(1)s,%(2)s,%(3)s,%(4)s,%(5)s)"
                ),
                terms,
            ),
        ):
            self._descriptors._execute_many(statement, values)

    def _count(self, job_id):
        return self._descriptors._row(
            (
                "SELECT COUNT(*) AS vector_count FROM relevance_record_vectors v JOIN "
                "relevance_vector_record_versions r ON r.version_id=v.version_id JOIN "
                "relevance_vector_facets f ON f.facet_digest=v.facet_digest JOIN "
                "plugin_domain_record_current c ON c.current_version_brane_id=r.version_id AND "
                "c.record_id=r.record_id AND c.content_object_id=r.content_object_id AND "
                "c.declaring_plugin_id=f.source_plugin_id WHERE v.job_id=%(1)s AND "
                "c.lifecycle_state='active' "
            ),
            (job_id,),
        )["vector_count"]

    def _space(self, job_id):
        row = self._descriptors._row(
            (
                "SELECT s.* FROM relevance_vector_spaces s JOIN relevance_vector_generations g ON "
                "g.space_digest=s.space_digest WHERE g.job_id=%(1)s"
            ),
            (job_id,),
        )
        if row is None:
            raise MessageVectorStorageError("Record vector generation is unavailable.")
        return space_from_row(row)

    def _page(self, job_id, after, limit):
        if after is None:
            return self._descriptors._rows(
                (
                    "SELECT "
                    "v.version_id,v.facet_digest,r.record_id,r.content_object_id,f.facet_id,v.vector_data FROM "
                    "relevance_record_vectors v JOIN relevance_vector_record_versions r ON "
                    "r.version_id=v.version_id JOIN relevance_vector_facets f ON f.facet_digest=v.facet_digest "
                    "JOIN plugin_domain_record_current c ON c.current_version_brane_id=r.version_id AND "
                    "c.record_id=r.record_id AND c.content_object_id=r.content_object_id AND "
                    "c.declaring_plugin_id=f.source_plugin_id WHERE v.job_id=%(1)s AND "
                    "c.lifecycle_state='active'  ORDER BY v.version_id,v.facet_digest OFFSET 0 ROWS FETCH NEXT "
                    "%(2)s ROWS ONLY"
                ),
                (job_id, limit),
            )
        return self._descriptors._rows(
            (
                "SELECT "
                "v.version_id,v.facet_digest,r.record_id,r.content_object_id,f.facet_id,v.vector_data FROM "
                "relevance_record_vectors v JOIN relevance_vector_record_versions r ON "
                "r.version_id=v.version_id JOIN relevance_vector_facets f ON f.facet_digest=v.facet_digest "
                "JOIN plugin_domain_record_current c ON c.current_version_brane_id=r.version_id AND "
                "c.record_id=r.record_id AND c.content_object_id=r.content_object_id AND "
                "c.declaring_plugin_id=f.source_plugin_id WHERE v.job_id=%(1)s AND "
                "c.lifecycle_state='active'  AND (v.version_id>%(2)s OR (v.version_id=%(3)s AND "
                "v.facet_digest>%(4)s)) ORDER BY v.version_id,v.facet_digest OFFSET 0 ROWS FETCH NEXT "
                "%(5)s ROWS ONLY"
            ),
            (job_id, after[0], after[0], after[1], limit),
        )
