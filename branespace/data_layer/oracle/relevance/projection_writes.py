"""Oracle projection transitions borrow exactly one admitted writer."""

from functools import wraps

from oracledb import DatabaseError

from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.oracle.database.statements import execute, row
from branespace.data_layer.oracle.relevance.projection_records import COLUMN_NAMES, COLUMNS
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
            if error.args[0].code == 20030:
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
            + ",".join(":" + name for name in COLUMN_NAMES)
            + ")",
            values,
            clob_parameters=(
                "authorization_json",
                "source_authority_id",
                "source_corpus_id",
                "provider_id",
                "provider_plugin_id",
                "created_at",
                "updated_at",
                "last_acquired_at",
                "promotion_reserved_at",
                "promoted_at",
                "invalidated_at",
                "inflight_opened_at",
                "inflight_operation_id",
                "settled_operation_id",
            ),
        )
        return row(
            connection,
            "SELECT "
            + COLUMNS
            + " FROM relevance_host_projection_coordination WHERE job_id=:job_id",
            {"job_id": values["job_id"]},
        )
