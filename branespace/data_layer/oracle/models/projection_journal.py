"""Native, transaction-bound custody for exact projection operation evidence."""

from oracledb import DB_TYPE_CLOB

from branespace.data_layer.oracle.database.statements import execute, row, rows
from branespace.data_layer.relevance.vectors.commands import projection_write
from branespace.data_layer.relevance.vectors.journal_records import (
    COLUMNS,
    STATE_COLUMNS,
    record_from_row,
    record_values,
    require_change,
    require_page,
)
from branespace.kernel.ports.relevance.projection_journal import (
    ProjectionJournalError,
    ProjectionOperationRecord,
    ProjectionOperationState,
    require_journal_identity,
)


class OracleRelevanceProjectionJournalStore:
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
                    "SELECT job_id FROM relevance_projection_retirements WHERE job_id=:1",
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
                    + ") VALUES (:1,:2,:3,:4,:5,:6,:7,:8,:9,:10,:11,:12,:13,:14,:15,:16,:17,:18)",
                    values,
                    response_index=17,
                )
            else:
                changed = self._execute(
                    "UPDATE relevance_projection_operation_journal SET "
                    + ",".join(
                        name + "=" + value
                        for name, value in zip(
                            STATE_COLUMNS, (":1", ":2", ":3", ":4", ":5", ":6"), strict=True
                        )
                    )
                    + " WHERE operation_id=:7 AND job_id=:8 AND revision=:9 AND state=:10",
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
            "SELECT * FROM relevance_projection_operation_journal WHERE job_id=:1 AND operation_id=:2",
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
            "SELECT * FROM relevance_projection_operation_journal WHERE job_id=:1 "
            "AND operation_id" + comparison + ":2 ORDER BY operation_id "
            "OFFSET 0 ROWS FETCH NEXT :3 ROWS ONLY",
            (job_id, after_operation_id or "00000000-0000-0000-0000-000000000000", limit),
        )
        return tuple(record_from_row(value, parent) for value in values)

    def _row(self, statement, values):
        return row(self._connection, statement, values)

    def _rows(self, statement, values):
        return rows(self._connection, statement, values)

    def _execute(self, statement, values=None, *, response_index=None):
        if response_index is not None and values[response_index] is not None:
            values = list(values)
            values[response_index] = self._connection.createlob(
                DB_TYPE_CLOB, values[response_index]
            )
        return execute(self._connection, statement, values)

    def _atomic(self):
        return self._transactions.savepoint()
