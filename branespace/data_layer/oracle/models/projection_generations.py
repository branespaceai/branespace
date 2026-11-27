"""Native generation progress; source and ranking identity stay on the Core Job."""

from branespace.data_layer.common.relevance.vectors.artifact_operations import (
    batch_inputs,
    require_inheritance,
)
from branespace.data_layer.common.relevance.vectors.commands import projection_write
from branespace.data_layer.common.relevance.vectors.generation_records import (
    COLUMNS,
    record_from_row,
    record_values,
    require_change,
    require_retirement,
)
from branespace.data_layer.oracle.database.statements import execute, row
from branespace.kernel.ports.relevance.message_vectors import MessageVectorStorageError
from branespace.kernel.ports.relevance.projection_generations import (
    ProjectionBaseInheritance,
    ProjectionGenerationError,
    ProjectionGenerationRecord,
    ProjectionRetirementRecord,
)
from branespace.kernel.ports.relevance.projection_journal import require_journal_identity


class OracleRelevanceProjectionGenerationStore:
    def __init__(self, connection, transactions, *, coordination, journal, require_readable):
        self._connection, self._transactions = connection, transactions
        self._coordination, self._journal = coordination, journal
        self._require_readable = require_readable
        self._artifacts = OracleVectorArtifacts(connection)

    def inherit_base(self, *, job_id, base, operation, vector_space, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        with projection_write(self, scope), self._atomic():
            parent = self._coordination.get(job_id)
            require_inheritance(
                parent=parent,
                operation=operation,
                base=base,
                vector_space=vector_space,
                publication=self._get(job_id),
                base_parent=self._coordination.get(base.job_id),
                base_publication=self._get(base.job_id),
                journal=self._journal.get(job_id=job_id, operation_id=operation.operation_id),
            )
            generation = self._artifacts.ensure(parent)
            base_membership = self._artifacts.generation(base.job_id)
            receipt = ProjectionBaseInheritance(
                job_id,
                operation.operation_id,
                operation.digest,
                base.digest,
                base_membership["member_count"],
            )
            expected = (
                job_id,
                operation.operation_id,
                operation.digest,
                base.digest,
                receipt.inherited_count,
            )
            existing = self._row(
                "SELECT * FROM relevance_base_inheritances WHERE job_id=:1", (job_id,)
            )
            if existing is not None:
                if (
                    tuple(existing.values()) != expected
                    or generation["base_epoch"] != base_membership["published_epoch"]
                ):
                    raise ProjectionGenerationError("Vector base inheritance conflicts.")
                return receipt
            self._artifacts.retain_generation(job_id, vector_space)
            self._execute(
                "INSERT INTO relevance_base_inheritances VALUES (:1,:2,:3,:4,:5)", expected
            )
            self._execute(
                "UPDATE relevance_artifact_generations SET base_epoch=:1,member_count=:2 WHERE job_id=:3",
                (base_membership["published_epoch"], receipt.inherited_count, job_id),
            )
            return receipt

    def complete_batch(
        self, *, job_id, operation, message_sources, record_sources, tombstones, scope
    ):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        with projection_write(self, scope), self._atomic():
            parent = self._coordination.get(job_id)
            family, positive, negative, inputs = batch_inputs(
                parent=parent,
                operation=operation,
                journal=self._journal.get(job_id=job_id, operation_id=operation.operation_id),
                message_sources=message_sources,
                record_sources=record_sources,
                tombstones=tombstones,
            )
            generation = self._artifacts.ensure(parent)
            if generation["published_epoch"] is not None:
                raise ProjectionGenerationError("Published vector generation is not writable.")
            existing = self._row(
                "SELECT input_digest FROM relevance_vector_batch_completions WHERE job_id=:1 AND operation_id=:2",
                (job_id, operation.operation_id),
            )
            if existing is not None:
                if existing["input_digest"] != inputs:
                    raise ProjectionGenerationError("Vector completion inputs conflict.")
                return
            keys = tuple((source, facet) for source, _, facet, _ in positive)
            if keys:
                markers = ",".join(f"(:{2 + i * 2},:{3 + i * 2})" for i in range(len(keys)))
                values = self._artifacts.rows(
                    "SELECT d.source_id,d.facet_digest,d.operation_id,a.version_id,a.content_object_id,"
                    "p.artifact_digest AS payload_id FROM relevance_vector_changes d "
                    "JOIN relevance_vector_artifacts a ON a.artifact_digest=d.artifact_digest "
                    "LEFT JOIN relevance_vector_payloads p ON p.artifact_digest=a.artifact_digest "
                    "WHERE d.job_id=:1 AND (d.source_id,d.facet_digest) IN (" + markers + ")",
                    (job_id, *(value for key in keys for value in key)),
                )
                actual = {
                    (v["source_id"], v["version_id"], v["facet_digest"], v["content_object_id"])
                    for v in values
                    if v["operation_id"] == operation.operation_id and v["payload_id"] is not None
                }
                if actual != set(positive) or len(values) != len(positive):
                    raise ProjectionGenerationError(
                        "Expected vector outputs were not published by this operation."
                    )
            self._require_current_sources(parent, family, positive, negative)
            if negative:
                self._artifacts.retain_facets(parent, tuple(facet for _, _, facet in negative))
                changes = tuple((source, facet, None) for source, _, facet in negative)
                self._artifacts.stage(parent, changes)
            self._execute(
                "INSERT INTO relevance_vector_batch_completions VALUES (:1,:2,:3)",
                (job_id, operation.operation_id, inputs),
            )

    def _require_current_sources(self, parent, family, positive, negative):
        sources = tuple(sorted({item[0] for item in (*positive, *negative)}))
        if not sources:
            return
        if family == "message":
            markers = ",".join(":" + str(i + 1) for i in range(len(sources)))
            values = self._artifacts.rows(
                "SELECT message_id AS source_id,message_id AS version_id,content_object_id,eligible "
                "FROM conversation_relevance_messages WHERE message_id IN (" + markers + ")",
                sources,
            )
            by_id = {value["source_id"]: value for value in values}
            invalid = any(
                source not in by_id or by_id[source]["version_id"] != version
                for source, version, _ in negative
            ) or any(
                source not in by_id
                or not by_id[source]["eligible"]
                or by_id[source]["content_object_id"] != content
                for source, _, _, content in positive
            )
        else:
            markers = ",".join(":" + str(i + 2) for i in range(len(sources)))
            plugin = parent.authorization.payload["source_plugin_id"]
            from branespace.data_layer.oracle.database.statements import rows

            values = rows(
                self._connection,
                "SELECT record_id AS source_id,current_version_brane_id AS version_id,"
                "content_object_id,lifecycle_state "
                "FROM plugin_domain_record_current WHERE DBMS_LOB.COMPARE(declaring_plugin_id,:1)=0 "
                "AND record_id IN (" + markers + ")",
                (plugin, *sources),
                clob_parameters=("1",) if len(plugin.encode("utf-8")) > 4000 else (),
            )
            by_id = {value["source_id"]: value for value in values}
            invalid = any(
                source not in by_id or by_id[source]["version_id"] != version
                for source, version, _ in negative
            ) or any(
                source not in by_id
                or by_id[source]["version_id"] != version
                or by_id[source]["lifecycle_state"] != "active"
                or by_id[source]["content_object_id"] != content
                for source, version, _, content in positive
            )
        if invalid:
            raise ProjectionGenerationError("Current source differs from the completed batch.")

    def save(self, *, record, previous, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        if type(record) is not ProjectionGenerationRecord:
            raise ProjectionGenerationError("Projection generation record is invalid.")
        with projection_write(self, scope), self._atomic():
            if self.get_retirement(job_id=record.job_id) is not None:
                raise ProjectionGenerationError("Retired generation cannot be changed.")
            existing = self._get(record.job_id)
            if existing == record:
                return existing
            if existing != previous:
                raise ProjectionGenerationError("Projection generation compare-and-set failed.")
            parent = self._coordination.get(record.job_id)
            journal = self._journal.get(job_id=record.job_id, operation_id=record.last_operation_id)
            base, base_parent = None, None
            if previous is None and record.base_job_id is not None:
                base = self._get(record.base_job_id)
                base_parent = self._coordination.get(record.base_job_id)
            require_change(
                record, previous, parent=parent, journal=journal, base=base, base_parent=base_parent
            )
            self._artifacts.ensure(parent)
            if (
                record.base_inheritance_complete
                and self._row(
                    "SELECT job_id FROM relevance_base_inheritances WHERE job_id=:1 AND base_generation_digest=:2",
                    (record.job_id, parent.base_generation.digest),
                )
                is None
            ):
                raise ProjectionGenerationError("Logical base inheritance is incomplete.")
            if (
                previous is not None
                and record.state.value != "abandoned"
                and journal.operation.operation_kind.value == "apply"
                and self._row(
                    "SELECT job_id FROM relevance_vector_batch_completions WHERE job_id=:1 AND operation_id=:2",
                    (record.job_id, journal.operation.operation_id),
                )
                is None
            ):
                raise ProjectionGenerationError("Vector batch completion is unavailable.")
            values = record_values(record)
            if previous is None:
                changed = self._execute(
                    "INSERT INTO relevance_projection_generations ("
                    + ",".join(COLUMNS)
                    + ") VALUES (:1,:2,:3,:4,:5,:6,:7,:8)",
                    values,
                )
            else:
                changed = self._execute(
                    "UPDATE relevance_projection_generations SET last_operation_id=:1,state=:2,"
                    "indexed_through_revision=:3,inherited_state_materialized=:4,revision=:5 "
                    "WHERE job_id=:6 AND revision=:7 AND state=:8",
                    (*values[3:], record.job_id, previous.revision, previous.state.value),
                )
            if changed != 1:
                raise ProjectionGenerationError("Projection generation compare-and-set failed.")
        return record

    def get_retirement(self, *, job_id):
        self._require_readable()
        require_journal_identity(job_id)
        value = self._row(
            "SELECT job_id,request_digest FROM relevance_projection_retirements WHERE job_id=:1",
            (job_id,),
        )
        return None if value is None else ProjectionRetirementRecord(**value)

    def retire(self, *, record, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        if type(record) is not ProjectionRetirementRecord:
            raise ProjectionGenerationError("Projection retirement record is invalid.")
        with projection_write(self, scope), self._atomic():
            existing = self.get_retirement(job_id=record.job_id)
            if existing is not None:
                if existing != record:
                    raise ProjectionGenerationError("Projection retirement request conflicts.")
                return existing
            previous = self._get(record.job_id)
            retired = require_retirement(
                record, parent=self._coordination.get(record.job_id), generation=previous
            )
            self._execute(
                "INSERT INTO relevance_projection_retirements (job_id,request_digest) "
                "VALUES (:1,:2)",
                (record.job_id, record.request_digest),
            )
            if retired is not None:
                changed = self._execute(
                    "UPDATE relevance_projection_generations SET state='abandoned',revision=:1 "
                    "WHERE job_id=:2 AND revision=:3 AND state=:4",
                    (retired.revision, record.job_id, previous.revision, previous.state.value),
                )
                if changed != 1:
                    raise ProjectionGenerationError("Projection retirement compare-and-set failed.")
            # Native child vectors and lexical rows follow their canonical FKs.
            # Source objects, journal, base generation and DDL custody remain.
            self._artifacts.retire(record.job_id)
        return record

    def _get(self, job_id):
        return record_from_row(
            self._row("SELECT * FROM relevance_projection_generations WHERE job_id=:1", (job_id,))
        )

    def get(self, *, job_id):
        self._require_readable()
        require_journal_identity(job_id)
        return self._get(job_id)

    def _row(self, statement, values):
        return row(self._connection, statement, values)

    def _execute(self, statement, values=None):
        return execute(self._connection, statement, values)

    def _atomic(self):
        return self._transactions.savepoint()


class OracleVectorArtifacts:
    """Private logical membership; native serving slots remain separately custodied."""

    def __init__(self, connection):
        self.db = connection

    def rows(self, statement, values=None):
        from branespace.data_layer.oracle.database.statements import rows

        return rows(self.db, statement, values)

    def generation(self, job_id, *, lock=False):
        return row(
            self.db,
            "SELECT * FROM relevance_artifact_generations WHERE job_id=:job"
            + (" FOR UPDATE" if lock else ""),
            {"job": job_id},
        )

    def coordinates(self, parent):
        from branespace.data_layer.common.relevance.vectors.artifact_values import (
            inherited_scope_coordinates,
            scope_coordinates,
        )

        if parent.base_generation is None:
            return scope_coordinates(parent)
        base = self.generation(parent.base_generation.job_id)
        scope = (
            None
            if base is None
            else row(
                self.db,
                "SELECT * FROM relevance_artifact_scopes WHERE scope_digest=:1",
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
        scope = row(
            self.db,
            "SELECT * FROM relevance_artifact_scopes WHERE scope_digest=:1",
            (coordinates[0],),
        )
        if scope is None:
            execute(self.db, "INSERT INTO relevance_artifact_scopes VALUES (:1,:2,:3)", coordinates)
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
            "(job_id,scope_digest,lineage_id,epoch,base_job_id,member_count) VALUES (:1,:2,:3,:4,:5,0)",
            (parent.job_id, coordinates[0], lineage, epoch, base_id),
        )
        from branespace.data_layer.oracle.models.native_vector_layout import (
            INDEX_DIGEST,
            INDEX_KIND,
        )

        if (
            parent.ranking_descriptor.index_kind_id,
            parent.ranking_descriptor.index_kind_digest,
        ) == (INDEX_KIND, INDEX_DIGEST):
            # Empty generations still have a concrete space before their first payload.
            execute(
                self.db,
                "INSERT INTO relevance_vector_generations(job_id,space_digest) "
                "SELECT :1,e.space_digest FROM message_embedding_spaces e WHERE e.space_digest=:2 "
                "AND e.ready_event_id IS NOT NULL AND NOT EXISTS "
                "(SELECT 1 FROM relevance_vector_generations WHERE job_id=:3)",
                (parent.job_id, parent.ranking_descriptor.vector_space_digest, parent.job_id),
            )
        return self.generation(parent.job_id, lock=True)

    def retain_space(self, vector_space):
        from branespace.data_layer.common.relevance.vectors.records import (
            SPACE_COLUMNS,
            space_from_row,
            space_values,
        )

        existing = row(
            self.db,
            "SELECT * FROM relevance_vector_spaces WHERE space_digest=:1",
            (vector_space.digest,),
        )
        if existing is None:
            execute(
                self.db,
                "INSERT INTO relevance_vector_spaces (space_digest,"
                + ",".join(SPACE_COLUMNS)
                + ") VALUES ("
                + ",".join(f":{index}" for index in range(1, len(SPACE_COLUMNS) + 2))
                + ")",
                space_values(vector_space),
            )
        elif space_from_row(existing) != vector_space:
            raise MessageVectorStorageError("Stored vector space conflicts.")

    def retain_generation(self, job_id, vector_space):
        self.retain_space(vector_space)
        existing = row(
            self.db,
            "SELECT space_digest FROM relevance_vector_generations WHERE job_id=:1",
            (job_id,),
        )
        if existing is None:
            execute(
                self.db,
                "INSERT INTO relevance_vector_generations(job_id,space_digest) VALUES (:1,:2)",
                (job_id, vector_space.digest),
            )
        elif existing["space_digest"] != vector_space.digest:
            raise MessageVectorStorageError("Message vector generation conflicts.")

    def retain_facets(self, parent, digests):
        from oracledb import DB_TYPE_CLOB

        declarations = {
            item.facet_declaration_digest: item.facet_id for item in parent.facet_set.declarations
        }
        selected = tuple(sorted(set(digests)))
        if not selected or any(digest not in declarations for digest in selected):
            raise ProjectionGenerationError("Vector artifact facet differs.")
        markers = ",".join(":" + str(i + 1) for i in range(len(selected)))
        current = {
            item["facet_digest"]: item
            for item in self.rows(
                "SELECT * FROM relevance_vector_facets WHERE facet_digest IN (" + markers + ")",
                selected,
            )
        }
        plugin = parent.authorization.payload["source_plugin_id"]
        missing = []
        for digest in selected:
            expected = (digest, plugin, declarations[digest])
            if digest not in current:
                missing.append(expected)
            elif tuple(current[digest].values()) != expected:
                raise ProjectionGenerationError("Vector artifact facet conflicts.")
        if missing:
            with self.db.cursor() as cursor:
                cursor.setinputsizes(None, DB_TYPE_CLOB, DB_TYPE_CLOB)
                cursor.executemany("INSERT INTO relevance_vector_facets VALUES (:1,:2,:3)", missing)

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
        markers = ",".join(f"(:{2 + i * 2},:{3 + i * 2})" for i in range(len(changes)))
        previous = self.rows(
            "SELECT source_id,facet_digest,artifact_digest FROM relevance_vector_members "
            "WHERE job_id=:1 AND (source_id,facet_digest) IN (" + markers + ")",
            (parent.job_id, *(v for source, facet, _ in changes for v in (source, facet))),
        )
        with self.db.cursor() as cursor:
            cursor.executemany(
                "MERGE INTO relevance_vector_changes d USING (SELECT :1 AS job_id,:2 AS source_id,"
                ":3 AS facet_digest,:4 AS artifact_digest,:5 AS operation_id FROM dual) n "
                "ON (d.job_id=n.job_id AND d.source_id=n.source_id AND d.facet_digest=n.facet_digest) "
                "WHEN MATCHED THEN UPDATE SET d.artifact_digest=n.artifact_digest,d.operation_id=n.operation_id "
                "WHEN NOT MATCHED THEN INSERT(job_id,source_id,facet_digest,artifact_digest,operation_id) "
                "VALUES(n.job_id,n.source_id,n.facet_digest,n.artifact_digest,n.operation_id)",
                [
                    (parent.job_id, source, facet, artifact, operation.operation_id)
                    for source, facet, artifact in changes
                ],
            )
        difference = sum(artifact is not None for _, _, artifact in changes) - len(previous)
        execute(
            self.db,
            "UPDATE relevance_artifact_generations SET member_count=member_count+:1 WHERE job_id=:2",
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
        markers = ",".join(f":{i + 1}" for i in range(len(artifacts)))
        execute(
            self.db,
            "DELETE FROM relevance_vector_payloads WHERE artifact_digest IN (" + markers + ") "
            "AND NOT EXISTS (SELECT 1 FROM relevance_vector_memberships m "
            "WHERE m.artifact_digest=relevance_vector_payloads.artifact_digest) "
            "AND NOT EXISTS (SELECT 1 FROM relevance_vector_changes d "
            "JOIN relevance_artifact_generations g ON g.job_id=d.job_id "
            "WHERE d.artifact_digest=relevance_vector_payloads.artifact_digest AND g.retired=0)",
            artifacts,
        )

    def promote(self, job_id):
        generation = self.generation(job_id, lock=True)
        if generation is None:
            if row(
                self.db, "SELECT 1 FROM relevance_projection_generations WHERE job_id=:1", (job_id,)
            ):
                raise ProjectionGenerationError("Vector membership publication is unavailable.")
            return
        if generation["retired"]:
            raise ProjectionGenerationError("Vector membership publication is unavailable.")
        if generation["published_epoch"] == generation["epoch"]:
            return
        if generation["base_job_id"] is not None and generation["base_epoch"] is None:
            raise ProjectionGenerationError("Vector base inheritance is incomplete.")
        execute(
            self.db,
            "UPDATE relevance_vector_memberships m SET finish_epoch=:1 WHERE lineage_id=:2 "
            "AND finish_epoch IS NULL AND EXISTS (SELECT 1 FROM relevance_vector_changes d "
            "WHERE d.job_id=:3 AND d.source_id=m.source_id AND d.facet_digest=m.facet_digest)",
            (generation["epoch"], generation["lineage_id"], job_id),
        )
        execute(
            self.db,
            "INSERT INTO relevance_vector_memberships "
            "(lineage_id,source_id,facet_digest,start_epoch,artifact_digest) "
            "SELECT :1,source_id,facet_digest,:2,artifact_digest FROM relevance_vector_changes "
            "WHERE job_id=:3 AND artifact_digest IS NOT NULL",
            (generation["lineage_id"], generation["epoch"], job_id),
        )
        execute(
            self.db,
            "UPDATE relevance_artifact_generations SET published_epoch=epoch WHERE job_id=:1",
            (job_id,),
        )

    def retire(self, job_id):
        generation = self.generation(job_id, lock=True)
        if generation is not None:
            if generation["published_epoch"] is not None:
                raise ProjectionGenerationError("Published artifact membership cannot be retired.")
            execute(
                self.db,
                "UPDATE relevance_artifact_generations SET retired=1 WHERE job_id=:1",
                (job_id,),
            )
            # Erase only private output no published interval or unfinished Job
            # still references. Immutable headers and operation receipts remain.
            execute(
                self.db,
                "DELETE FROM relevance_vector_payloads WHERE artifact_digest IN ("
                "SELECT artifact_digest FROM relevance_vector_changes WHERE job_id=:1) "
                "AND NOT EXISTS (SELECT 1 FROM relevance_vector_memberships m "
                "WHERE m.artifact_digest=relevance_vector_payloads.artifact_digest) "
                "AND NOT EXISTS (SELECT 1 FROM relevance_vector_changes d "
                "JOIN relevance_artifact_generations g ON g.job_id=d.job_id "
                "WHERE d.artifact_digest=relevance_vector_payloads.artifact_digest AND g.retired=0)",
                (job_id,),
            )
