"""Native generation progress; source and ranking identity stay on the Core Job."""

from contextlib import contextmanager

from branespace.data_layer.common.relevance.vectors.commands import projection_write
from branespace.data_layer.common.relevance.vectors.generation_records import (
    COLUMNS,
    inheritance_values,
    message_sources_changed,
    record_from_row,
    record_sources_changed,
    require_inheritance_replay,
)
from branespace.data_layer.common.relevance.vectors.generation_storage import (
    ProjectionGenerationStorage,
)
from branespace.kernel.ports.relevance.projection_generations import (
    ProjectionGenerationError,
    ProjectionGenerationRecord,
    ProjectionRetirementRecord,
)
from branespace.kernel.ports.relevance.projection_journal import require_journal_identity


class PostgreSQLRelevanceProjectionGenerationStore(ProjectionGenerationStorage):
    _BATCH_INPUT = (
        "SELECT input_digest FROM relevance_vector_batch_completions WHERE job_id=%s AND "
        "operation_id=%s"
    )
    _INSERT_COMPLETION = "INSERT INTO relevance_vector_batch_completions VALUES (%s,%s,%s)"
    _BASE_RECEIPT = (
        "SELECT job_id FROM relevance_base_inheritances WHERE job_id=%s AND "
        "base_generation_digest=%s"
    )
    _BATCH_RECEIPT = (
        "SELECT job_id FROM relevance_vector_batch_completions WHERE job_id=%s AND operation_id=%s"
    )
    _UPDATE_GENERATION = (
        "UPDATE relevance_projection_generations SET "
        "last_operation_id=%s,state=%s,indexed_through_revision=%s,"
        "inherited_state_materialized=%s,revision=%s WHERE job_id=%s AND revision=%s AND "
        "state=%s"
    )
    _INSERT_RETIREMENT = (
        "INSERT INTO relevance_projection_retirements (job_id,request_digest) VALUES (%s,%s)"
    )
    _ABANDON_GENERATION = (
        "UPDATE relevance_projection_generations SET state='abandoned',revision=%s WHERE "
        "job_id=%s AND revision=%s AND state=%s"
    )

    def inherit_base(self, *, job_id, base, operation, vector_space, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        with projection_write(self, scope), self._atomic():
            generation, base_membership = self._inheritance_membership(
                job_id, base, operation, vector_space
            )
            existing = self._row(
                "SELECT * FROM relevance_base_inheritances WHERE job_id=%s", (job_id,)
            )
            receipt, expected = inheritance_values(job_id, operation, base, base_membership)
            if existing is not None:
                require_inheritance_replay(existing, expected, generation, base_membership)
                return receipt
            self._vectors._retain_generation(job_id, vector_space)
            self._execute(
                "INSERT INTO relevance_base_inheritances VALUES (%s,%s,%s,%s,%s)", expected
            )
            self._execute(
                "UPDATE relevance_artifact_generations SET base_epoch=%s,member_count=%s WHERE job_id=%s",
                (base_membership["published_epoch"], receipt.inherited_count, job_id),
            )
            return receipt

    def complete_batch(
        self, *, job_id, operation, message_sources, record_sources, tombstones, scope
    ):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        with projection_write(self, scope), self._atomic():
            self._complete_batch(job_id, operation, message_sources, record_sources, tombstones)

    def _batch_outputs(self, job_id, keys):
        return self._artifacts.rows(
            "SELECT d.source_id,d.facet_digest,d.operation_id,a.version_id,a.content_object_id,"
            "p.artifact_digest AS payload_id "
            "FROM relevance_vector_changes d JOIN relevance_vector_artifacts a "
            "ON a.artifact_digest=d.artifact_digest "
            "LEFT JOIN relevance_vector_payloads p ON p.artifact_digest=a.artifact_digest "
            "WHERE d.job_id=%s AND (d.source_id,d.facet_digest) IN ("
            + ",".join("(%s,%s)" for _ in keys)
            + ")",
            (job_id, *(value for key in keys for value in key)),
        )

    def _stage_tombstones(self, parent, family, negative):
        # Retain facet descriptors for a tombstone-only first generation as well.
        facets = {
            item.facet_declaration_digest: item.facet_id for item in parent.facet_set.declarations
        }
        wanted = {facet for _, _, facet in negative}
        old = {
            row["facet_digest"]: row
            for row in self._artifacts.rows(
                "SELECT facet_digest,source_plugin_id,facet_id FROM relevance_vector_facets "
                "WHERE facet_digest IN (" + ",".join("%s" for _ in wanted) + ")",
                tuple(wanted),
            )
        }
        plugin = parent.authorization.payload["source_plugin_id"]
        if any(
            (old[facet]["source_plugin_id"], old[facet]["facet_id"]) != (plugin, facets[facet])
            for facet in wanted & old.keys()
        ):
            raise ProjectionGenerationError("Vector facet identity conflicts.")
        self._artifacts.execute_many(
            "INSERT INTO relevance_vector_facets VALUES (%s,%s,%s)",
            ((facet, plugin, facets[facet]) for facet in wanted if facet not in old),
        )
        self._artifacts.stage(parent, tuple((source, facet, None) for source, _, facet in negative))
        if family == "message":
            from .native_vector_publication import remove_sources

            remove_sources(
                self._connection,
                self._transactions,
                record=parent,
                # This native layout stores text only. Image tombstones
                # retain their own logical facet without removing text.
                source_ids=tuple(
                    source for source, _, facet in negative if facets[facet] == "message.text"
                ),
            )

    def _require_current_sources(self, parent, family, positive, negative):
        sources = tuple(sorted({item[0] for item in (*positive, *negative)}))
        if not sources:
            return
        markers = ",".join("%s" for _ in sources)
        if family == "message":
            rows = self._artifacts.rows(
                "SELECT message_id AS source_id,message_id AS version_id,content_object_id,eligible "
                "FROM conversation_relevance_messages WHERE message_id IN (" + markers + ")",
                sources,
            )
            if message_sources_changed(rows, positive, negative):
                raise ProjectionGenerationError(
                    "Current message source differs from the completed batch."
                )
        else:
            rows = self._artifacts.rows(
                "SELECT record_id AS source_id,current_version_brane_id AS version_id,"
                "content_object_id,lifecycle_state "
                "FROM plugin_domain_record_current WHERE declaring_plugin_id=%s AND record_id IN ("
                + markers
                + ")",
                (parent.authorization.payload["source_plugin_id"], *sources),
            )
            if record_sources_changed(rows, positive, negative):
                raise ProjectionGenerationError(
                    "Current record source differs from the completed batch."
                )

    def save(self, *, record, previous, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        if type(record) is not ProjectionGenerationRecord:
            raise ProjectionGenerationError("Projection generation record is invalid.")
        with projection_write(self, scope), self._atomic():
            record = self._save_generation(record, previous)
        return record

    def _insert_generation(self, values):
        return self._execute(
            "INSERT INTO relevance_projection_generations ("
            + ",".join(COLUMNS)
            + ") VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            values,
        )

    def get_retirement(self, *, job_id):
        self._require_readable()
        require_journal_identity(job_id)
        value = self._row(
            "SELECT job_id,request_digest FROM relevance_projection_retirements WHERE job_id=%s",
            (job_id,),
        )
        return None if value is None else ProjectionRetirementRecord(**value)

    def retire(self, *, record, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        if type(record) is not ProjectionRetirementRecord:
            raise ProjectionGenerationError("Projection retirement record is invalid.")
        with projection_write(self, scope), self._atomic():
            record = self._retire_generation(record)
        return record

    def _get(self, job_id):
        return record_from_row(
            self._row("SELECT * FROM relevance_projection_generations WHERE job_id=%s", (job_id,))
        )

    def get(self, *, job_id):
        self._require_readable()
        require_journal_identity(job_id)
        return self._get(job_id)

    def _row(self, statement, values):
        with self._connection.execute(statement, values) as cursor:
            return cursor.fetchone()

    def _execute(self, statement, values=None):
        return self._connection.execute(statement, values or ()).rowcount

    @contextmanager
    def _atomic(self):
        self._execute("SAVEPOINT relevance_projection_generation_write")
        try:
            yield
        except BaseException:
            self._execute("ROLLBACK TO relevance_projection_generation_write")
            self._execute("RELEASE relevance_projection_generation_write")
            raise
        else:
            self._execute("RELEASE relevance_projection_generation_write")
