"""Native generation progress; source and ranking identity stay on the Core Job."""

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
from branespace.data_layer.sqlserver.database.statements import execute, execute_many, row
from branespace.kernel.ports.relevance.projection_generations import (
    ProjectionGenerationError,
    ProjectionGenerationRecord,
    ProjectionRetirementRecord,
)
from branespace.kernel.ports.relevance.projection_journal import require_journal_identity


class SQLServerRelevanceProjectionGenerationStore(ProjectionGenerationStorage):
    _BATCH_INPUT = (
        "SELECT input_digest FROM relevance_vector_batch_completions WHERE job_id=%(1)s AND "
        "operation_id=%(2)s"
    )
    _INSERT_COMPLETION = "INSERT INTO relevance_vector_batch_completions VALUES (%(1)s,%(2)s,%(3)s)"
    _BASE_RECEIPT = (
        "SELECT job_id FROM relevance_base_inheritances WHERE job_id=%(1)s AND "
        "base_generation_digest=%(2)s"
    )
    _BATCH_RECEIPT = (
        "SELECT job_id FROM relevance_vector_batch_completions WHERE job_id=%(1)s AND "
        "operation_id=%(2)s"
    )
    _UPDATE_GENERATION = (
        "UPDATE relevance_projection_generations SET "
        "last_operation_id=%(1)s,state=%(2)s,indexed_through_revision=%(3)s,"
        "inherited_state_materialized=%(4)s,revision=%(5)s WHERE job_id=%(6)s AND "
        "revision=%(7)s AND state=%(8)s"
    )
    _INSERT_RETIREMENT = (
        "INSERT INTO relevance_projection_retirements (job_id,request_digest) VALUES (%(1)s,%(2)s)"
    )
    _ABANDON_GENERATION = (
        "UPDATE relevance_projection_generations SET state='abandoned',revision=%(1)s WHERE "
        "job_id=%(2)s AND revision=%(3)s AND state=%(4)s"
    )

    def inherit_base(self, *, job_id, base, operation, vector_space, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        with projection_write(self, scope), self._atomic():
            generation, base_membership = self._inheritance_membership(
                job_id, base, operation, vector_space
            )
            existing = self._row(
                "SELECT * FROM relevance_base_inheritances WHERE job_id=%(1)s", (job_id,)
            )
            receipt, expected = inheritance_values(job_id, operation, base, base_membership)
            if existing is not None:
                require_inheritance_replay(existing, expected, generation, base_membership)
                return receipt
            self._vectors._retain_generation(job_id, vector_space)
            self._execute(
                "INSERT INTO relevance_base_inheritances VALUES (%(1)s,%(2)s,%(3)s,%(4)s,%(5)s)",
                expected,
            )
            self._execute(
                "UPDATE relevance_artifact_generations SET base_epoch=%(1)s,member_count=%(2)s WHERE job_id=%(3)s",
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
        predicate = " OR ".join(
            f"(d.source_id=%({2 * i + 2})s AND d.facet_digest=%({2 * i + 3})s)"
            for i in range(len(keys))
        )
        return self._artifacts.rows(
            "SELECT d.source_id,d.facet_digest,d.operation_id,a.version_id,a.content_object_id,"
            "p.artifact_digest AS payload_id FROM relevance_vector_changes d "
            "JOIN relevance_vector_artifacts a ON a.artifact_digest=d.artifact_digest "
            "LEFT JOIN relevance_vector_payloads p ON p.artifact_digest=a.artifact_digest "
            "WHERE d.job_id=%(1)s AND (" + predicate + ")",
            (job_id, *(value for key in keys for value in key)),
        )

    def _stage_tombstones(self, parent, family, negative):
        facets = {
            item.facet_declaration_digest: item.facet_id for item in parent.facet_set.declarations
        }
        wanted = tuple(sorted({facet for _, _, facet in negative}))
        markers = ",".join(f"%({i})s" for i in range(1, len(wanted) + 1))
        present = {
            value["facet_digest"]: value
            for value in self._artifacts.rows(
                "SELECT facet_digest,source_plugin_id,facet_id FROM relevance_vector_facets "
                "WHERE facet_digest IN (" + markers + ")",
                wanted,
            )
        }
        plugin = parent.authorization.payload["source_plugin_id"]
        if any(
            (value["source_plugin_id"], value["facet_id"]) != (plugin, facets[facet])
            for facet, value in present.items()
        ):
            raise ProjectionGenerationError("Vector facet identity conflicts.")
        execute_many(
            self._connection,
            "INSERT INTO relevance_vector_facets SELECT %(1)s,%(2)s,%(3)s "
            "WHERE NOT EXISTS (SELECT 1 FROM relevance_vector_facets WHERE facet_digest=%(1)s)",
            ((facet, plugin, facets[facet]) for facet in wanted if facet not in present),
        )
        self._artifacts.stage(parent, tuple((source, facet, None) for source, _, facet in negative))

    def _require_current_sources(self, parent, family, positive, negative):
        sources = tuple(sorted({item[0] for item in (*positive, *negative)}))
        if not sources:
            return
        if family == "message":
            markers = ",".join(f"%({i})s" for i in range(1, len(sources) + 1))
            records = self._artifacts.rows(
                "SELECT message_id AS source_id,message_id AS version_id,content_object_id,eligible "
                "FROM conversation_relevance_messages WHERE message_id IN (" + markers + ")",
                sources,
            )
            if message_sources_changed(records, positive, negative):
                raise ProjectionGenerationError(
                    "Current message source differs from the completed batch."
                )
        else:
            markers = ",".join(f"%({i})s" for i in range(2, len(sources) + 2))
            records = self._artifacts.rows(
                "SELECT record_id AS source_id,current_version_brane_id AS version_id,"
                "content_object_id,lifecycle_state "
                "FROM plugin_domain_record_current WHERE declaring_plugin_id=%(1)s AND record_id IN ("
                + markers
                + ")",
                (parent.authorization.payload["source_plugin_id"], *sources),
            )
            if record_sources_changed(records, positive, negative):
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
            + ") VALUES (%(1)s,%(2)s,%(3)s,%(4)s,%(5)s,%(6)s,%(7)s,%(8)s)",
            values,
        )

    def get_retirement(self, *, job_id):
        self._require_readable()
        require_journal_identity(job_id)
        value = self._row(
            "SELECT job_id,request_digest FROM relevance_projection_retirements WHERE job_id=%(1)s",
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
            self._row(
                "SELECT * FROM relevance_projection_generations WHERE job_id=%(1)s", (job_id,)
            )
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
