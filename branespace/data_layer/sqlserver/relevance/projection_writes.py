"""SQLServer projection transitions borrow exactly one admitted writer."""

from functools import wraps

from pyodbc import DatabaseError

from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.sqlserver.database.statements import execute, native_error_number, row
from branespace.data_layer.sqlserver.relevance.projection_records import COLUMN_NAMES, COLUMNS
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionValidationError,
)


def projection_write(method):
    @wraps(method)
    def mutate(store, *args, **kwargs):
        store._transactions.require_writable(store._connection)
        try:
            with (
                repository_write(store, store._transactions._scope),
                store._transactions.savepoint(),
            ):
                return method(store, *args, **kwargs)
        except DatabaseError as error:
            if native_error_number(error) == 50030:
                raise RelevanceHostProjectionValidationError(
                    "Relevance projection transition violates its durable contract."
                ) from None
            raise

    return mutate


def insert_projection(connection, transactions, values):
    transactions.require_writable(connection)
    with transactions.savepoint():
        execute(
            connection,
            "INSERT INTO relevance_host_projection_coordination ("
            + COLUMNS
            + ") VALUES ("
            + ",".join(f"%({name})s" for name in COLUMN_NAMES)
            + ")",
            values,
        )
        return row(
            connection,
            f"SELECT {COLUMNS} FROM relevance_host_projection_coordination WHERE job_id=%(job_id)s",
            {"job_id": values["job_id"]},
        )
