"""SQL Server immutable vector artifacts and private generation membership."""

from branespace.data_layer.common.relevance.vectors.artifact_values import (
    artifact_value,
    inherited_scope_coordinates,
    require_operation_outputs,
    scope_coordinates,
)
from branespace.data_layer.sqlserver.database.statements import execute, execute_many, rows
from branespace.kernel.ports.relevance.projection_generations import ProjectionGenerationError


class SQLServerVectorArtifacts:
    def __init__(self, connection):
        self.db = connection

    def rows(self, sql, values=()):
        return rows(self.db, sql, values)

    def row(self, sql, values=()):
        records = self.rows(sql, values)
        if len(records) > 1:
            raise ProjectionGenerationError("Vector membership identity is ambiguous.")
        return None if not records else records[0]

    def generation(self, job_id):
        return self.row(
            "SELECT * FROM relevance_artifact_generations WHERE job_id=%(1)s", (job_id,)
        )

    def coordinates(self, parent):
        if parent.base_generation is None:
            return scope_coordinates(parent)
        base = self.generation(parent.base_generation.job_id)
        scope = (
            None
            if base is None
            else self.row(
                "SELECT * FROM relevance_artifact_scopes WHERE scope_digest=%(1)s",
                (base["scope_digest"],),
            )
        )
        return inherited_scope_coordinates(parent, base, scope)

    def ensure(self, parent):
        # All callers own the selected writer's cross-process serialization lock.
        coordinates = self.coordinates(parent)
        current = self.generation(parent.job_id)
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
            "SELECT * FROM relevance_artifact_scopes WHERE scope_digest=%(1)s", (coordinates[0],)
        )
        if scope is None:
            execute(
                self.db,
                "INSERT INTO relevance_artifact_scopes VALUES (%(1)s,%(2)s,%(3)s)",
                coordinates,
            )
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
        execute(
            self.db,
            "INSERT INTO relevance_artifact_generations "
            "(job_id,scope_digest,lineage_id,epoch,base_job_id,member_count) "
            "VALUES (%(1)s,%(2)s,%(3)s,%(4)s,%(5)s,0)",
            (parent.job_id, coordinates[0], lineage, epoch, base_id),
        )
        return self.generation(parent.job_id)

    def retain(self, parent, space, vectors):
        """Retain bounded new outputs; never read or copy the base payload corpus."""
        generation = self.ensure(parent)
        artifacts = tuple(
            artifact_value(parent, space, item, scope_digest=generation["scope_digest"])
            for item in vectors
        )
        keys = tuple(value for item in artifacts for value in (item.source_id, item.facet_digest))
        predicate = " OR ".join(
            f"(source_id=%({2 * i + 3})s AND facet_digest=%({2 * i + 4})s)"
            for i in range(len(artifacts))
        )
        require_operation_outputs(
            parent,
            artifacts,
            self.rows(
                "SELECT source_id,facet_digest,artifact_digest,operation_id FROM relevance_vector_changes "
                "WHERE job_id=%(1)s AND operation_id=%(2)s AND (" + predicate + ")",
                (parent.job_id, parent.inflight_operation.operation_id, *keys),
            ),
        )
        facets = {
            item.facet_declaration_digest: item.facet_id for item in parent.facet_set.declarations
        }
        wanted = tuple(sorted({item.facet_digest for item in artifacts}))
        markers = ",".join(f"%({i})s" for i in range(1, len(wanted) + 1))
        old_facets = {
            row["facet_digest"]: row
            for row in self.rows(
                "SELECT * FROM relevance_vector_facets WHERE facet_digest IN (" + markers + ")",
                wanted,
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
        execute_many(
            self.db,
            "INSERT INTO relevance_vector_facets VALUES (%(1)s,%(2)s,%(3)s)",
            ((facet, plugin, facets[facet]) for facet in wanted if facet not in old_facets),
        )
        ids = tuple(item.artifact_digest for item in artifacts)
        markers = ",".join(f"%({i})s" for i in range(1, len(ids) + 1))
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
                "SELECT artifact_digest,vector_data FROM relevance_vector_payloads "
                "WHERE artifact_digest IN (" + markers + ")",
                ids,
            )
        }
        old_terms = {}
        term_rows = self.rows(
            "SELECT TOP (65537) artifact_digest,token,term_count FROM relevance_artifact_terms "
            "WHERE artifact_digest IN (" + markers + ") ORDER BY artifact_digest,token",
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
        execute_many(
            self.db,
            "INSERT INTO relevance_vector_artifacts VALUES (%(1)s,%(2)s,%(3)s,%(4)s,%(5)s,%(6)s,%(7)s,%(8)s,%(9)s)",
            (item.metadata for item in artifacts if item.artifact_digest not in old_metadata),
        )
        missing = tuple(item for item in artifacts if item.artifact_digest not in old_payload)
        execute_many(
            self.db,
            "INSERT INTO relevance_vector_payloads VALUES (%(1)s,%(2)s,%(3)s,%(4)s)",
            (
                (item.artifact_digest, item.version_id, item.content_object_id, item.vector_data)
                for item in missing
            ),
        )
        execute_many(
            self.db,
            "INSERT INTO relevance_artifact_terms VALUES (%(1)s,%(2)s,%(3)s)",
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
        predicate = " OR ".join(
            f"(source_id=%({2 * i + 2})s AND facet_digest=%({2 * i + 3})s)"
            for i in range(len(changes))
        )
        previous = self.rows(
            "SELECT source_id,facet_digest,artifact_digest FROM relevance_vector_members WHERE job_id=%(1)s AND ("
            + predicate
            + ")",
            (parent.job_id, *keys),
        )
        execute_many(
            self.db,
            "UPDATE relevance_vector_changes SET artifact_digest=%(4)s,operation_id=%(5)s "
            "WHERE job_id=%(1)s AND source_id=%(2)s AND facet_digest=%(3)s; "
            "IF @@ROWCOUNT=0 INSERT INTO relevance_vector_changes "
            "(job_id,source_id,facet_digest,artifact_digest,operation_id) VALUES (%(1)s,%(2)s,%(3)s,%(4)s,%(5)s)",
            (
                (parent.job_id, source, facet, artifact, operation.operation_id)
                for source, facet, artifact in changes
            ),
        )
        difference = sum(artifact is not None for _, _, artifact in changes) - len(previous)
        execute(
            self.db,
            "UPDATE relevance_artifact_generations SET member_count=member_count+%(1)s WHERE job_id=%(2)s",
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
        markers = ",".join(f"%({i + 1})s" for i in range(len(artifacts)))
        execute(
            self.db,
            "DELETE p FROM relevance_vector_payloads p WHERE p.artifact_digest IN ("
            + markers
            + ") "
            "AND NOT EXISTS (SELECT 1 FROM relevance_vector_memberships m "
            "WHERE m.artifact_digest=p.artifact_digest) "
            "AND NOT EXISTS (SELECT 1 FROM relevance_vector_changes d "
            "JOIN relevance_artifact_generations g ON g.job_id=d.job_id "
            "WHERE d.artifact_digest=p.artifact_digest AND g.retired=0)",
            artifacts,
        )

    def promote(self, job_id):
        """Run only in the exact Core promotion writer, after its canonical CAS."""
        generation = self.generation(job_id)
        if generation is None:
            if (
                self.row(
                    "SELECT job_id FROM relevance_projection_generations WHERE job_id=%(1)s",
                    (job_id,),
                )
                is None
            ):
                return
            raise ProjectionGenerationError("Vector membership publication is unavailable.")
        if generation["retired"]:
            raise ProjectionGenerationError("Vector membership publication is unavailable.")
        if generation["published_epoch"] == generation["epoch"]:
            return
        if generation["base_job_id"] is not None and generation["base_epoch"] is None:
            raise ProjectionGenerationError("Vector base inheritance is incomplete.")
        execute(
            self.db,
            "UPDATE m SET finish_epoch=%(1)s FROM relevance_vector_memberships m "
            "WHERE lineage_id=%(2)s AND finish_epoch IS NULL AND EXISTS ("
            "SELECT 1 FROM relevance_vector_changes d WHERE d.job_id=%(3)s "
            "AND d.source_id=m.source_id AND d.facet_digest=m.facet_digest)",
            (generation["epoch"], generation["lineage_id"], job_id),
        )
        execute(
            self.db,
            "INSERT INTO relevance_vector_memberships (lineage_id,source_id,facet_digest,start_epoch,artifact_digest) "
            "SELECT %(1)s,source_id,facet_digest,%(2)s,artifact_digest FROM relevance_vector_changes "
            "WHERE job_id=%(3)s AND artifact_digest IS NOT NULL",
            (generation["lineage_id"], generation["epoch"], job_id),
        )
        execute(
            self.db,
            "UPDATE relevance_artifact_generations SET published_epoch=epoch WHERE job_id=%(1)s",
            (job_id,),
        )

    def retire(self, job_id):
        generation = self.generation(job_id)
        if generation is None:
            return
        if generation["published_epoch"] is not None:
            raise ProjectionGenerationError("Published artifact membership cannot be retired.")
        execute(
            self.db,
            "UPDATE relevance_artifact_generations SET retired=1 WHERE job_id=%(1)s",
            (job_id,),
        )
        # Every published interval and unfinished Job retains payload custody.
        execute(
            self.db,
            "DELETE p FROM relevance_vector_payloads p WHERE EXISTS ("
            "SELECT 1 FROM relevance_vector_changes d WHERE d.job_id=%(1)s AND d.artifact_digest=p.artifact_digest) "
            "AND NOT EXISTS (SELECT 1 FROM relevance_vector_memberships m WHERE m.artifact_digest=p.artifact_digest) "
            "AND NOT EXISTS (SELECT 1 FROM relevance_vector_changes d "
            "JOIN relevance_artifact_generations g ON g.job_id=d.job_id "
            "WHERE d.artifact_digest=p.artifact_digest AND g.retired=0)",
            (job_id,),
        )
