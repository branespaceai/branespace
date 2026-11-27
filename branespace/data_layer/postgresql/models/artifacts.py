"""PostgreSQL immutable artifact custody and private generation membership deltas."""

from branespace.data_layer.common.relevance.vectors.artifact_values import (
    artifact_value,
    inherited_scope_coordinates,
    require_operation_outputs,
    scope_coordinates,
)
from branespace.data_layer.common.relevance.vectors.records import (
    SPACE_COLUMNS,
    space_from_row,
    space_values,
)
from branespace.kernel.ports.relevance.message_vectors import MessageVectorStorageError
from branespace.kernel.ports.relevance.projection_generations import ProjectionGenerationError


class PostgreSQLVectorArtifacts:
    def __init__(self, connection):
        self.db = connection

    def retain_generation(self, job_id, vector_space):
        """Retain a complete space descriptor even before the first payload."""
        existing = self.row(
            "SELECT * FROM relevance_vector_spaces WHERE space_digest=%s", (vector_space.digest,)
        )
        if existing is None:
            self.db.execute(
                "INSERT INTO relevance_vector_spaces (space_digest,"
                + ",".join(SPACE_COLUMNS)
                + ") VALUES ("
                + ",".join("%s" for _ in range(len(SPACE_COLUMNS) + 1))
                + ")",
                space_values(vector_space),
            )
        elif space_from_row(existing) != vector_space:
            raise MessageVectorStorageError("Stored vector space conflicts.")
        existing = self.row(
            "SELECT space_digest FROM relevance_vector_generations WHERE job_id=%s", (job_id,)
        )
        if existing is None:
            self.db.execute(
                "INSERT INTO relevance_vector_generations(job_id,space_digest) VALUES (%s,%s)",
                (job_id, vector_space.digest),
            )
        elif existing["space_digest"] != vector_space.digest:
            raise MessageVectorStorageError("Message vector generation conflicts.")

    def rows(self, sql, values=()):
        with self.db.execute(sql, values) as cursor:
            return tuple(dict(row) for row in cursor.fetchall())

    def row(self, sql, values=()):
        rows = self.rows(sql, values)
        if len(rows) > 1:
            raise ProjectionGenerationError("Vector membership identity is ambiguous.")
        return None if not rows else rows[0]

    def execute_many(self, statement, values):
        with self.db.cursor() as cursor:
            cursor.executemany(statement, values)

    def generation(self, job_id, *, lock=False):
        return self.row(
            "SELECT * FROM relevance_artifact_generations WHERE job_id=%s"
            + (" FOR UPDATE" if lock else ""),
            (job_id,),
        )

    def coordinates(self, parent):
        if parent.base_generation is None:
            return scope_coordinates(parent)
        base = self.generation(parent.base_generation.job_id)
        scope = (
            None
            if base is None
            else self.row(
                "SELECT * FROM relevance_artifact_scopes WHERE scope_digest=%s",
                (base["scope_digest"],),
            )
        )
        return inherited_scope_coordinates(parent, base, scope)

    def ensure(self, parent):
        coordinates = self.coordinates(parent)
        current = self.generation(parent.job_id, lock=True)
        base_id = None if parent.base_generation is None else parent.base_generation.job_id
        epoch = parent.authorization.target_generation.generation
        if current is not None:
            if (
                current["scope_digest"] != coordinates[0]
                or current["epoch"] != epoch
                or current["base_job_id"] != base_id
                or current["retired"]
            ):
                raise ProjectionGenerationError("Vector membership generation differs.")
            return current
        scope = self.row(
            "SELECT * FROM relevance_artifact_scopes WHERE scope_digest=%s", (coordinates[0],)
        )
        if scope is None:
            self.db.execute("INSERT INTO relevance_artifact_scopes VALUES (%s,%s,%s)", coordinates)
        elif tuple(scope.values()) != coordinates:
            raise ProjectionGenerationError("Vector artifact scope conflicts.")
        base = None if base_id is None else self.generation(base_id)
        if base_id is not None and (
            base is None
            or base["scope_digest"] != coordinates[0]
            or base["published_epoch"] is None
            or base["retired"]
            or epoch <= base["epoch"]
        ):
            raise ProjectionGenerationError("Published base membership is unavailable.")
        lineage = parent.job_id if base is None else base["lineage_id"]
        self.db.execute(
            "INSERT INTO relevance_artifact_generations "
            "(job_id,scope_digest,lineage_id,epoch,base_job_id,member_count) VALUES (%s,%s,%s,%s,%s,0)",
            (parent.job_id, coordinates[0], lineage, epoch, base_id),
        )
        return self.generation(parent.job_id)

    def retain(self, parent, space, vectors):
        """Retain only the caller's bounded new outputs, never hydrate a base corpus."""
        generation = self.ensure(parent)
        artifacts = tuple(
            artifact_value(parent, space, item, scope_digest=generation["scope_digest"])
            for item in vectors
        )
        private = self.rows(
            "SELECT source_id,facet_digest,artifact_digest,operation_id FROM relevance_vector_changes "
            "WHERE job_id=%s AND (source_id,facet_digest) IN ("
            + ",".join("(%s,%s)" for _ in artifacts)
            + ")",
            (
                parent.job_id,
                *(value for item in artifacts for value in (item.source_id, item.facet_digest)),
            ),
        )
        require_operation_outputs(parent, artifacts, private)
        facets = {
            item.facet_declaration_digest: item.facet_id for item in parent.facet_set.declarations
        }
        wanted = {item.facet_digest for item in artifacts}
        markers = ",".join("%s" for _ in wanted)
        old_facets = {
            row["facet_digest"]: row
            for row in self.rows(
                "SELECT * FROM relevance_vector_facets WHERE facet_digest IN (" + markers + ")",
                tuple(wanted),
            )
        }
        plugin = parent.authorization.payload["source_plugin_id"]
        for facet in wanted:
            old = old_facets.get(facet)
            if old is not None and (old["source_plugin_id"], old["facet_id"]) != (
                plugin,
                facets[facet],
            ):
                raise ProjectionGenerationError("Vector facet identity conflicts.")
        self.execute_many(
            "INSERT INTO relevance_vector_facets VALUES (%s,%s,%s)",
            ((facet, plugin, facets[facet]) for facet in wanted if facet not in old_facets),
        )
        ids = tuple(item.artifact_digest for item in artifacts)
        markers = ",".join("%s" for _ in ids)
        old_metadata = {
            row["artifact_digest"]: row
            for row in self.rows(
                "SELECT * FROM relevance_vector_artifacts WHERE artifact_digest IN ("
                + markers
                + ")",
                ids,
            )
        }
        old_payload = {
            row["artifact_digest"]: bytes(row["vector_data"])
            for row in self.rows(
                "SELECT artifact_digest,vector_data FROM relevance_vector_payloads WHERE artifact_digest IN ("
                + markers
                + ")",
                ids,
            )
        }
        old_terms = {}
        term_rows = self.rows(
            "SELECT artifact_digest,token,term_count FROM relevance_artifact_terms "
            "WHERE artifact_digest IN (" + markers + ") ORDER BY artifact_digest,token LIMIT 65537",
            ids,
        )
        if len(term_rows) > 65536:
            raise ProjectionGenerationError("Vector artifact terms exceed their bound.")
        for row in term_rows:
            old_terms.setdefault(row["artifact_digest"], []).append(
                (row["token"], row["term_count"])
            )
        for item in artifacts:
            old = old_metadata.get(item.artifact_digest)
            if old is not None and tuple(old.values()) != item.metadata:
                raise ProjectionGenerationError("Vector artifact metadata conflicts.")
            if item.artifact_digest in old_payload and (
                old_payload[item.artifact_digest] != item.vector_data
                or tuple(old_terms.get(item.artifact_digest, ())) != item.lexical_terms
            ):
                raise ProjectionGenerationError("Vector artifact payload conflicts.")
        self.execute_many(
            "INSERT INTO relevance_vector_artifacts VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (item.metadata for item in artifacts if item.artifact_digest not in old_metadata),
        )
        missing = tuple(item for item in artifacts if item.artifact_digest not in old_payload)
        self.execute_many(
            "INSERT INTO relevance_vector_payloads VALUES (%s,%s,%s,%s)",
            (
                (item.artifact_digest, item.version_id, item.content_object_id, item.vector_data)
                for item in missing
            ),
        )
        self.execute_many(
            "INSERT INTO relevance_artifact_terms VALUES (%s,%s,%s)",
            (
                (item.artifact_digest, token, count)
                for item in missing
                for token, count in item.lexical_terms
            ),
        )
        self.stage(
            parent,
            tuple((item.source_id, item.facet_digest, item.artifact_digest) for item in artifacts),
        )

    def stage(self, parent, changes):
        """Apply only bounded keys to a private overlay, without altering the base."""
        if not changes or len(changes) > 256 or len({item[:2] for item in changes}) != len(changes):
            raise ProjectionGenerationError("Vector change batch is invalid.")
        generation = self.ensure(parent)
        if generation["published_epoch"] is not None or (
            generation["base_job_id"] is not None and generation["base_epoch"] is None
        ):
            raise ProjectionGenerationError("Vector generation is not writable.")
        operation = parent.inflight_operation
        if operation is None or operation.operation_kind.value != "apply":
            raise ProjectionGenerationError("Exact vector apply operation is unavailable.")
        keys = tuple(value for source, facet, _ in changes for value in (source, facet))
        markers = ",".join("(%s,%s)" for _ in changes)
        previous = self.rows(
            "SELECT source_id,facet_digest,artifact_digest FROM relevance_vector_members "
            "WHERE job_id=%s AND (source_id,facet_digest) IN (" + markers + ")",
            (parent.job_id, *keys),
        )
        self.execute_many(
            "INSERT INTO relevance_vector_changes "
            "(job_id,source_id,facet_digest,artifact_digest,operation_id) VALUES (%s,%s,%s,%s,%s) "
            "ON CONFLICT(job_id,source_id,facet_digest) DO UPDATE SET "
            "artifact_digest=excluded.artifact_digest,operation_id=excluded.operation_id",
            (
                (parent.job_id, source, facet, artifact, operation.operation_id)
                for source, facet, artifact in changes
            ),
        )
        difference = sum(artifact is not None for _, _, artifact in changes) - len(previous)
        self.db.execute(
            "UPDATE relevance_artifact_generations SET member_count=member_count+%s WHERE job_id=%s",
            (difference, parent.job_id),
        )

        self._release_payloads(
            tuple(
                sorted(
                    {
                        row["artifact_digest"]
                        for row in previous
                        if row["artifact_digest"] is not None
                    }
                    - {artifact for _, _, artifact in changes if artifact is not None}
                )
            )
        )

    def _release_payloads(self, artifacts):
        """Collect only replaced page outputs whose durable custody has ended."""
        if not artifacts:
            return
        markers = ",".join("%s" for _ in artifacts)
        self.db.execute(
            "DELETE FROM relevance_vector_payloads WHERE artifact_digest IN (" + markers + ") "
            "AND NOT EXISTS (SELECT 1 FROM relevance_vector_memberships m "
            "WHERE m.artifact_digest=relevance_vector_payloads.artifact_digest) "
            "AND NOT EXISTS (SELECT 1 FROM relevance_vector_changes d "
            "JOIN relevance_artifact_generations g ON g.job_id=d.job_id "
            "WHERE d.artifact_digest=relevance_vector_payloads.artifact_digest AND g.retired=0)",
            artifacts,
        )

    def promote(self, job_id):
        """Called only in the exact Core promotion writer, after its canonical CAS."""
        generation = self.generation(job_id, lock=True)
        if generation is None or generation["retired"]:
            raise ProjectionGenerationError("Vector membership publication is unavailable.")
        if generation["published_epoch"] == generation["epoch"]:
            return
        if generation["base_job_id"] is not None and generation["base_epoch"] is None:
            raise ProjectionGenerationError("Vector base inheritance is incomplete.")
        self.db.execute(
            "UPDATE relevance_vector_memberships SET finish_epoch=%s WHERE lineage_id=%s "
            "AND finish_epoch IS NULL AND EXISTS (SELECT 1 FROM relevance_vector_changes d "
            "WHERE d.job_id=%s AND d.source_id=relevance_vector_memberships.source_id "
            "AND d.facet_digest=relevance_vector_memberships.facet_digest)",
            (generation["epoch"], generation["lineage_id"], job_id),
        )
        self.db.execute(
            "INSERT INTO relevance_vector_memberships "
            "(lineage_id,source_id,facet_digest,start_epoch,artifact_digest) "
            "SELECT %s,source_id,facet_digest,%s,artifact_digest FROM relevance_vector_changes "
            "WHERE job_id=%s AND artifact_digest IS NOT NULL",
            (generation["lineage_id"], generation["epoch"], job_id),
        )
        self.db.execute(
            "UPDATE relevance_artifact_generations SET published_epoch=epoch WHERE job_id=%s",
            (job_id,),
        )

    def retire(self, job_id):
        generation = self.generation(job_id, lock=True)
        if generation is not None:
            if generation["published_epoch"] is not None:
                raise ProjectionGenerationError("Published artifact membership cannot be retired.")
            self.db.execute(
                "UPDATE relevance_artifact_generations SET retired=1 WHERE job_id=%s", (job_id,)
            )
            # Release only canonically retired private output. Published history
            # and every unfinished Job retain their immutable payload custody.
            self.db.execute(
                "DELETE FROM relevance_vector_payloads WHERE artifact_digest IN ("
                "SELECT artifact_digest FROM relevance_vector_changes WHERE job_id=%s) "
                "AND NOT EXISTS (SELECT 1 FROM relevance_vector_memberships m "
                "WHERE m.artifact_digest=relevance_vector_payloads.artifact_digest) "
                "AND NOT EXISTS (SELECT 1 FROM relevance_vector_changes d "
                "JOIN relevance_artifact_generations g ON g.job_id=d.job_id "
                "WHERE d.artifact_digest=relevance_vector_payloads.artifact_digest AND g.retired=0)",
                (job_id,),
            )
