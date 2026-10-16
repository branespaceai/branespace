"""Native generation progress; source and ranking identity stay on the Core Job."""

from contextlib import contextmanager

from branespace.data_layer.relevance_vectors.generation_records import (
    COLUMNS,
    record_from_row,
    record_values,
    require_change,
)
from branespace.kernel.ports.relevance.projection_generations import (
    ProjectionGenerationError,
    ProjectionGenerationRecord,
)
from branespace.kernel.ports.relevance.projection_journal import require_journal_identity


class PostgreSQLRelevanceProjectionGenerationStore:
    def __init__(self, connection, transactions, *, coordination, journal, require_readable):
        self._connection, self._transactions = connection, transactions
        self._coordination, self._journal = coordination, journal
        self._require_readable = require_readable

    def save(self, *, record, previous, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        if type(record) is not ProjectionGenerationRecord:
            raise ProjectionGenerationError("Projection generation record is invalid.")
        with self._atomic():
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

    def _get(self, job_id):
        return record_from_row(
            self._row("SELECT * FROM relevance_projection_generations WHERE job_id=%s", (job_id,))
        )

    def get(self, *, job_id):
        self._require_readable()
        require_journal_identity(job_id)
        return self._get(job_id)

    def _row(self, statement, values):
        return self._connection.execute(statement, values).fetchone()

    def _execute(self, statement, values=None):
        return self._connection.execute(statement, values).rowcount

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
