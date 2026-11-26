"""Fragment rollback for ordinary canonical appends with derived projections."""

from contextlib import contextmanager

from branespace.data_layer.sqlite.transactions.unit_of_work import (
    discard_after_unconfirmed_rollback,
)
from branespace.kernel.ports.substrate.transactions import TransactionRollbackOutcomeUnknownError


@contextmanager
def event_projection_boundary(connection):
    connection.execute("SAVEPOINT recipient_rejection_append")
    try:
        yield
        connection.execute("RELEASE SAVEPOINT recipient_rejection_append")
    except BaseException:
        try:
            connection.execute("ROLLBACK TO SAVEPOINT recipient_rejection_append")
            connection.execute("RELEASE SAVEPOINT recipient_rejection_append")
        except BaseException:
            discard_after_unconfirmed_rollback(connection)
            raise TransactionRollbackOutcomeUnknownError(
                "recipient_rejection_append_rollback_unknown"
            ) from None
        raise
