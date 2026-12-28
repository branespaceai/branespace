"""Native, transaction-bound custody for exact projection operation evidence."""

from contextlib import contextmanager

from branespace.data_layer.common.relevance.vectors import journal_storage
from branespace.data_layer.common.relevance.vectors.journal_records import COLUMNS, STATE_COLUMNS


class PostgreSQLRelevanceProjectionJournalStore:
    _retirement_sql = "SELECT job_id FROM relevance_projection_retirements WHERE job_id=%s"
    _get_sql = (
        "SELECT * FROM relevance_projection_operation_journal WHERE job_id=%s AND operation_id=%s"
    )
    _page_sql = (
        "SELECT * FROM relevance_projection_operation_journal WHERE job_id=%s "
        "AND operation_id{comparison}%s ORDER BY operation_id "
        "LIMIT %s"
    )
    _insert_sql = (
        "INSERT INTO relevance_projection_operation_journal ("
        + ",".join(COLUMNS)
        + ") VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"
    )
    _update_sql = (
        "UPDATE relevance_projection_operation_journal SET "
        + ",".join(
            name + "=" + value
            for name, value in zip(STATE_COLUMNS, ("%s", "%s", "%s", "%s", "%s", "%s"), strict=True)
        )
        + " WHERE operation_id=%s AND job_id=%s AND revision=%s AND state=%s"
    )

    def __init__(self, connection, transactions, *, coordination, require_readable):
        self._connection, self._transactions = connection, transactions
        self._coordination, self._require_readable = coordination, require_readable

    save = journal_storage.save
    _get = journal_storage._get
    get = journal_storage.get
    list_page = journal_storage.list_page

    def _row(self, statement, values):
        return self._connection.execute(statement, values).fetchone()

    def _rows(self, statement, values):
        return tuple(self._connection.execute(statement, values).fetchall())

    def _execute(self, statement, values=None, *, response_index=None):
        return self._connection.execute(statement, values).rowcount

    @contextmanager
    def _atomic(self):
        self._execute("SAVEPOINT relevance_projection_journal_write")
        try:
            yield
        except BaseException:
            self._execute("ROLLBACK TO relevance_projection_journal_write")
            self._execute("RELEASE relevance_projection_journal_write")
            raise
        else:
            self._execute("RELEASE relevance_projection_journal_write")
