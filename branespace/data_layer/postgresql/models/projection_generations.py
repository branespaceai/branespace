"""Native generation progress; source and ranking identity stay on the Core Job."""

from contextlib import contextmanager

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
from branespace.kernel.ports.relevance.projection_generations import (
    ProjectionBaseInheritance,
    ProjectionGenerationError,
    ProjectionGenerationRecord,
    ProjectionRetirementRecord,
)
from branespace.kernel.ports.relevance.projection_journal import require_journal_identity


class PostgreSQLRelevanceProjectionGenerationStore:
    def __init__(
        self, connection, transactions, *, coordination, journal, vectors, require_readable
    ):
        self._connection, self._transactions = connection, transactions
        self._coordination, self._journal = coordination, journal
        self._require_readable = require_readable
        self._vectors, self._artifacts = vectors, vectors._artifacts

    def inherit_base(self, *, job_id, base, operation, vector_space, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        with projection_write(self, scope), self._atomic():
            parent = self._coordination.get(job_id)
            publication = self._get(job_id)
            journal = self._journal.get(job_id=job_id, operation_id=operation.operation_id)
            require_inheritance(
                parent=parent,
                operation=operation,
                base=base,
                vector_space=vector_space,
                publication=publication,
                base_parent=self._coordination.get(base.job_id),
                base_publication=self._get(base.job_id),
                journal=journal,
            )
            generation = self._artifacts.ensure(parent)
            base_membership = self._artifacts.generation(base.job_id)
            existing = self._row(
                "SELECT * FROM relevance_base_inheritances WHERE job_id=%s", (job_id,)
            )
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
            if existing is not None:
                if (
                    tuple(existing.values()) != expected
                    or generation["base_epoch"] != base_membership["published_epoch"]
                ):
                    raise ProjectionGenerationError("Vector base inheritance conflicts.")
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
            parent = self._coordination.get(job_id)
            journal = self._journal.get(job_id=job_id, operation_id=operation.operation_id)
            family, positive, negative, inputs = batch_inputs(
                parent=parent,
                operation=operation,
                journal=journal,
                message_sources=message_sources,
                record_sources=record_sources,
                tombstones=tombstones,
            )
            generation = self._artifacts.ensure(parent)
            if generation["published_epoch"] is not None:
                raise ProjectionGenerationError("Published vector generation is not writable.")
            existing = self._row(
                "SELECT input_digest FROM relevance_vector_batch_completions WHERE job_id=%s AND operation_id=%s",
                (job_id, operation.operation_id),
            )
            if existing is not None:
                if existing["input_digest"] != inputs:
                    raise ProjectionGenerationError("Vector completion inputs conflict.")
                return
            keys = tuple((source, facet) for source, _, facet, _ in positive)
            if keys:
                rows = self._artifacts.rows(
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
                actual = {
                    (
                        row["source_id"],
                        row["version_id"],
                        row["facet_digest"],
                        row["content_object_id"],
                    )
                    for row in rows
                    if row["operation_id"] == operation.operation_id
                    and row["payload_id"] is not None
                }
                if actual != set(positive) or len(rows) != len(positive):
                    raise ProjectionGenerationError(
                        "Expected vector outputs were not published by this operation."
                    )
            self._require_current_sources(parent, family, positive, negative)
            if negative:
                # Retain facet descriptors for a tombstone-only first generation as well.
                facets = {
                    item.facet_declaration_digest: item.facet_id
                    for item in parent.facet_set.declarations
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
                    (old[facet]["source_plugin_id"], old[facet]["facet_id"])
                    != (plugin, facets[facet])
                    for facet in wanted & old.keys()
                ):
                    raise ProjectionGenerationError("Vector facet identity conflicts.")
                self._artifacts.execute_many(
                    "INSERT INTO relevance_vector_facets VALUES (%s,%s,%s)",
                    ((facet, plugin, facets[facet]) for facet in wanted if facet not in old),
                )
                self._artifacts.stage(
                    parent, tuple((source, facet, None) for source, _, facet in negative)
                )
            if family == "message" and negative:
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
            self._execute(
                "INSERT INTO relevance_vector_batch_completions VALUES (%s,%s,%s)",
                (job_id, operation.operation_id, inputs),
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
            by_id = {row["source_id"]: row for row in rows}
            if any(
                source not in by_id or by_id[source]["version_id"] != version
                for source, version, _ in negative
            ) or any(
                source not in by_id
                or not by_id[source]["eligible"]
                or by_id[source]["content_object_id"] != content
                for source, _, _, content in positive
            ):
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
            by_id = {row["source_id"]: row for row in rows}
            if any(
                source not in by_id or by_id[source]["version_id"] != version
                for source, version, _ in negative
            ) or any(
                source not in by_id
                or by_id[source]["version_id"] != version
                or by_id[source]["lifecycle_state"] != "active"
                or by_id[source]["content_object_id"] != content
                for source, version, _, content in positive
            ):
                raise ProjectionGenerationError(
                    "Current record source differs from the completed batch."
                )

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
                    "SELECT job_id FROM relevance_base_inheritances WHERE job_id=%s AND base_generation_digest=%s",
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
                    "SELECT job_id FROM relevance_vector_batch_completions WHERE job_id=%s AND operation_id=%s",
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
                    + ") VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                    values,
                )
            else:
                changed = self._execute(
                    "UPDATE relevance_projection_generations SET last_operation_id=%s,state=%s,"
                    "indexed_through_revision=%s,inherited_state_materialized=%s,revision=%s "
                    "WHERE job_id=%s AND revision=%s AND state=%s",
                    (*values[3:], record.job_id, previous.revision, previous.state.value),
                )
            if changed != 1:
                raise ProjectionGenerationError("Projection generation compare-and-set failed.")
        return record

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
                "INSERT INTO relevance_projection_retirements (job_id,request_digest) VALUES (%s,%s)",
                (record.job_id, record.request_digest),
            )
            if retired is not None:
                changed = self._execute(
                    "UPDATE relevance_projection_generations SET state='abandoned',revision=%s "
                    "WHERE job_id=%s AND revision=%s AND state=%s",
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
