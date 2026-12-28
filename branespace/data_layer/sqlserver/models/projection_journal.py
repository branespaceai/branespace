"""Native, transaction-bound custody for exact projection operation evidence."""

from branespace.data_layer.common.relevance.vectors import journal_storage
from branespace.data_layer.common.relevance.vectors.journal_records import COLUMNS, STATE_COLUMNS
from branespace.data_layer.sqlserver.database.statements import execute, row, rows


class SQLServerRelevanceProjectionJournalStore:
    _retirement_sql = "SELECT job_id FROM relevance_projection_retirements WHERE job_id=%(1)s"
    _get_sql = "SELECT * FROM relevance_projection_operation_journal WHERE job_id=%(1)s AND operation_id=%(2)s"
    _page_sql = (
        "SELECT * FROM relevance_projection_operation_journal WHERE job_id=%(1)s "
        "AND operation_id{comparison}%(2)s ORDER BY operation_id "
        "OFFSET 0 ROWS FETCH NEXT %(3)s ROWS ONLY"
    )
    _insert_sql = (
        "INSERT INTO relevance_projection_operation_journal ("
        + ",".join(COLUMNS)
        + ") VALUES (%(1)s,%(2)s,%(3)s,%(4)s,%(5)s,%(6)s,%(7)s,%(8)s,%(9)s,"
        "%(10)s,%(11)s,%(12)s,%(13)s,%(14)s,%(15)s,%(16)s,%(17)s,%(18)s)"
    )
    _update_sql = (
        "UPDATE relevance_projection_operation_journal SET "
        + ",".join(
            name + "=" + value
            for name, value in zip(
                STATE_COLUMNS,
                ("%(1)s", "%(2)s", "%(3)s", "%(4)s", "%(5)s", "%(6)s"),
                strict=True,
            )
        )
        + " WHERE operation_id=%(7)s AND job_id=%(8)s AND revision=%(9)s AND state=%(10)s"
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
        return execute(self._connection, statement, values)

    def _atomic(self):
        return self._transactions.savepoint()
