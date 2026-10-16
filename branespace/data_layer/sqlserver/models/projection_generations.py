"""Native generation progress; source and ranking identity stay on the Core Job."""

from branespace.data_layer.relevance_vectors.generation_records import (
    COLUMNS,
    record_from_row,
    record_values,
    require_change,
)
from branespace.data_layer.sqlserver.database.statements import execute, row
from branespace.kernel.ports.relevance.projection_generations import (
    ProjectionGenerationError,
    ProjectionGenerationRecord,
)
from branespace.kernel.ports.relevance.projection_journal import require_journal_identity


class SQLServerRelevanceProjectionGenerationStore:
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
                    + ") VALUES (%(1)s,%(2)s,%(3)s,%(4)s,%(5)s,%(6)s,%(7)s,%(8)s)",
                    values,
                )
            else:
                changed = self._execute(
                    "UPDATE relevance_projection_generations SET last_operation_id=%(1)s,state=%(2)s,"
                    "indexed_through_revision=%(3)s,inherited_state_materialized=%(4)s,revision=%(5)s "
                    "WHERE job_id=%(6)s AND revision=%(7)s AND state=%(8)s",
                    (*values[3:], record.job_id, previous.revision, previous.state.value),
                )
            if changed != 1:
                raise ProjectionGenerationError("Projection generation compare-and-set failed.")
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
