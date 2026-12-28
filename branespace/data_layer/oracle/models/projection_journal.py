"""Native, transaction-bound custody for exact projection operation evidence."""

from branespace.data_layer.common.relevance.vectors import journal_storage
from branespace.data_layer.common.relevance.vectors.journal_records import COLUMNS, STATE_COLUMNS
from branespace.data_layer.oracle.database.statements import dml_parameters, execute, row, rows


class OracleRelevanceProjectionJournalStore:
    _retirement_sql = "SELECT job_id FROM relevance_projection_retirements WHERE job_id=:1"
    _get_sql = (
        "SELECT * FROM relevance_projection_operation_journal WHERE job_id=:1 AND operation_id=:2"
    )
    _page_sql = (
        "SELECT * FROM relevance_projection_operation_journal WHERE job_id=:1 "
        "AND operation_id{comparison}:2 ORDER BY operation_id "
        "OFFSET 0 ROWS FETCH NEXT :3 ROWS ONLY"
    )
    _insert_sql = (
        "INSERT INTO relevance_projection_operation_journal ("
        + ",".join(COLUMNS)
        + ") VALUES (:1,:2,:3,:4,:5,:6,:7,:8,:9,:10,:11,:12,:13,:14,:15,:16,:17,:18)"
    )
    _update_sql = (
        "UPDATE relevance_projection_operation_journal SET "
        + ",".join(
            name + "=" + value
            for name, value in zip(STATE_COLUMNS, (":1", ":2", ":3", ":4", ":5", ":6"), strict=True)
        )
        + " WHERE operation_id=:7 AND job_id=:8 AND revision=:9 AND state=:10"
    )

    def __init__(self, connection, transactions, *, coordination, require_readable):
        self._connection, self._transactions = connection, transactions
        self._coordination, self._require_readable = coordination, require_readable

    save = journal_storage.save
    _get = journal_storage._get
    get = journal_storage.get
    list_page = journal_storage.list_page

    def _row(self, statement, values):
        return row(self._connection, statement, values)

    def _rows(self, statement, values):
        return rows(self._connection, statement, values)

    def _execute(self, statement, values=None, *, response_index=None):
        if response_index is not None and values[response_index] is not None:
            values = dml_parameters(self._connection, values, (str(response_index + 1),))
        return execute(self._connection, statement, values)

    def _atomic(self):
        return self._transactions.savepoint()
