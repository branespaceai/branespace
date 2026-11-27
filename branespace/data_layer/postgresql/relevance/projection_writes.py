"""Projection transitions borrow the selected writer; they never commit its scope."""

from functools import wraps

from branespace.data_layer.common.transactions.phase import repository_write
from branespace.kernel.ports.substrate.transactions import TransactionRollbackOutcomeUnknownError


def projection_write(method):
    @wraps(method)
    def mutate(store, *args, **kwargs):
        connection = store._connection
        store._transactions.require_writable(connection)
        with repository_write(store, store._transactions._scope):
            connection.execute("SAVEPOINT projection_transition")
            try:
                result = method(store, *args, **kwargs)
                connection.execute("RELEASE SAVEPOINT projection_transition")
                return result
            except BaseException:
                try:
                    connection.execute("ROLLBACK TO SAVEPOINT projection_transition")
                    connection.execute("RELEASE SAVEPOINT projection_transition")
                except BaseException as exc:
                    raise TransactionRollbackOutcomeUnknownError(
                        "Native projection rollback could not be confirmed."
                    ) from exc
                raise

    return mutate
