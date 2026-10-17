"""Native generation progress; source and ranking identity stay on the Core Job."""

from contextlib import contextmanager

from branespace.data_layer.relevance_vectors.generation_records import (
    COLUMNS,
    record_from_row,
    record_values,
    require_change,
    require_retirement,
)
from branespace.kernel.ports.relevance.projection_generations import (
    ProjectionGenerationError,
    ProjectionGenerationRecord,
    ProjectionRetirementRecord,
)
from branespace.kernel.ports.relevance.projection_journal import require_journal_identity


class SQLiteRelevanceProjectionGenerationStore:
    def __init__(self, connection, transactions, *, coordination, journal, require_readable):
        self._connection, self._transactions = connection, transactions
        self._coordination, self._journal = coordination, journal
        self._require_readable = require_readable

    def save(self, *, record, previous, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        if type(record) is not ProjectionGenerationRecord:
            raise ProjectionGenerationError("Projection generation record is invalid.")
        with self._atomic():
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
            values = record_values(record)
            if previous is None:
                changed = self._execute(
                    "INSERT INTO relevance_projection_generations ("
                    + ",".join(COLUMNS)
                    + ") VALUES (?,?,?,?,?,?,?,?)",
                    values,
                )
            else:
                changed = self._execute(
                    "UPDATE relevance_projection_generations SET last_operation_id=?,state=?,"
                    "indexed_through_revision=?,inherited_state_materialized=?,revision=? "
                    "WHERE job_id=? AND revision=? AND state=?",
                    (*values[3:], record.job_id, previous.revision, previous.state.value),
                )
            if changed != 1:
                raise ProjectionGenerationError("Projection generation compare-and-set failed.")
        return record

    def get_retirement(self, *, job_id):
        self._require_readable()
        require_journal_identity(job_id)
        value = self._row(
            "SELECT job_id,request_digest FROM relevance_projection_retirements WHERE job_id=?",
            (job_id,),
        )
        return None if value is None else ProjectionRetirementRecord(**value)

    def retire(self, *, record, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        if type(record) is not ProjectionRetirementRecord:
            raise ProjectionGenerationError("Projection retirement record is invalid.")
        with self._atomic():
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
                "INSERT INTO relevance_projection_retirements (job_id,request_digest) VALUES (?,?)",
                (record.job_id, record.request_digest),
            )
            if retired is not None:
                changed = self._execute(
                    "UPDATE relevance_projection_generations SET state='abandoned',revision=? "
                    "WHERE job_id=? AND revision=? AND state=?",
                    (retired.revision, record.job_id, previous.revision, previous.state.value),
                )
                if changed != 1:
                    raise ProjectionGenerationError("Projection retirement compare-and-set failed.")
            # Native child vectors and lexical rows follow their canonical FKs.
            # Source objects, journal, base generation and DDL custody remain.
            self._execute("DELETE FROM relevance_message_vectors WHERE job_id=?", (record.job_id,))
            self._execute("DELETE FROM relevance_record_vectors WHERE job_id=?", (record.job_id,))
        return record

    def _get(self, job_id):
        return record_from_row(
            self._row("SELECT * FROM relevance_projection_generations WHERE job_id=?", (job_id,))
        )

    def get(self, *, job_id):
        self._require_readable()
        require_journal_identity(job_id)
        return self._get(job_id)

    def _row(self, statement, values):
        cursor = self._connection.execute(statement, values)
        value = cursor.fetchone()
        return (
            None
            if value is None
            else dict(zip((c[0] for c in cursor.description), value, strict=True))
        )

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
