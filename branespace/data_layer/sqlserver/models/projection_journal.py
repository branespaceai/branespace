"""Native, transaction-bound custody for exact projection operation evidence."""

from branespace.data_layer.common.relevance.vectors.commands import projection_write
from branespace.data_layer.common.relevance.vectors.journal_records import (
    COLUMNS,
    STATE_COLUMNS,
    record_from_row,
    record_values,
    require_change,
    require_page,
)
from branespace.data_layer.sqlserver.database.statements import execute, row, rows
from branespace.kernel.ports.relevance.projection_journal import (
    ProjectionJournalError,
    ProjectionOperationRecord,
    ProjectionOperationState,
    require_journal_identity,
)


class SQLServerRelevanceProjectionJournalStore:
    def __init__(self, connection, transactions, *, coordination, require_readable):
        self._connection, self._transactions = connection, transactions
        self._coordination, self._require_readable = coordination, require_readable

    def save(self, *, record, previous, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        if type(record) is not ProjectionOperationRecord:
            raise ProjectionJournalError("Projection journal record is invalid.")
        with projection_write(self, scope), self._atomic():
            if (
                self._row(
                    "SELECT job_id FROM relevance_projection_retirements WHERE job_id=%(1)s",
                    (record.job_id,),
                )
                is not None
            ):
                raise ProjectionJournalError("Retired generation journal is immutable.")
            parent = self._coordination.get(record.job_id)
            existing = self._get(parent, record.job_id, record.operation.operation_id)
            if (
                existing == record
                and record.state is not ProjectionOperationState.EMBEDDING_DISPATCHED
            ):
                return existing
            require_change(record, previous, parent)
            if existing != previous:
                raise ProjectionJournalError("Projection journal compare-and-set failed.")
            values = record_values(record)
            if previous is None:
                changed = self._execute(
                    "INSERT INTO relevance_projection_operation_journal ("
                    + ",".join(COLUMNS)
                    + ") VALUES (%(1)s,%(2)s,%(3)s,%(4)s,%(5)s,%(6)s,%(7)s,%(8)s,%(9)s,"
                    "%(10)s,%(11)s,%(12)s,%(13)s,%(14)s,%(15)s,%(16)s,%(17)s,%(18)s)",
                    values,
                    response_index=17,
                )
            else:
                changed = self._execute(
                    "UPDATE relevance_projection_operation_journal SET "
                    + ",".join(
                        name + "=" + value
                        for name, value in zip(
                            STATE_COLUMNS,
                            ("%(1)s", "%(2)s", "%(3)s", "%(4)s", "%(5)s", "%(6)s"),
                            strict=True,
                        )
                    )
                    + " WHERE operation_id=%(7)s AND job_id=%(8)s AND revision=%(9)s AND state=%(10)s",
                    (
                        *values[12:],
                        record.operation.operation_id,
                        record.job_id,
                        previous.revision,
                        previous.state.value,
                    ),
                    response_index=5,
                )
            if changed != 1:
                raise ProjectionJournalError("Projection journal compare-and-set failed.")
        return record

    def _get(self, parent, job_id, operation_id):
        value = self._row(
            "SELECT * FROM relevance_projection_operation_journal WHERE job_id=%(1)s AND operation_id=%(2)s",
            (job_id, operation_id),
        )
        return None if value is None else record_from_row(value, parent)

    def get(self, *, job_id, operation_id):
        self._require_readable()
        require_journal_identity(job_id)
        require_journal_identity(operation_id)
        parent = self._coordination.get(job_id)
        return self._get(parent, job_id, operation_id)

    def list_page(self, *, job_id, after_operation_id=None, limit=64):
        self._require_readable()
        require_page(job_id, after_operation_id, limit)
        parent = self._coordination.get(job_id)
        comparison = ">=" if after_operation_id is None else ">"
        values = self._rows(
            "SELECT * FROM relevance_projection_operation_journal WHERE job_id=%(1)s "
            "AND operation_id" + comparison + "%(2)s ORDER BY operation_id "
            "OFFSET 0 ROWS FETCH NEXT %(3)s ROWS ONLY",
            (job_id, after_operation_id or "00000000-0000-0000-0000-000000000000", limit),
        )
        return tuple(record_from_row(value, parent) for value in values)

    def _row(self, statement, values):
        return row(self._connection, statement, values)

    def _rows(self, statement, values):
        return rows(self._connection, statement, values)

    def _execute(self, statement, values=None, *, response_index=None):
        return execute(self._connection, statement, values)

    def _atomic(self):
        return self._transactions.savepoint()
