"""Short, queued transactions for host projection coordination only."""

from contextlib import nullcontext
from functools import wraps

from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.sqlite.transactions.admission import defer_unstarted_write
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork


def queued_coordination_write(method=None, *, defer_busy=False):
    """Keep each DB-only transition behind the same admission as other writers.

    An enclosing transaction retains its ownership and outcome. Otherwise, the
    current-record read and fenced mutation share one short writer transaction.
    No source materialization, provider dispatch or receipt lookup belongs here.
    """

    if method is None:
        return lambda selected: queued_coordination_write(selected, defer_busy=defer_busy)

    @wraps(method)
    def wrapped(store, *args, **kwargs):
        connection = store._connection
        with (
            defer_unstarted_write(connection) if defer_busy else nullcontext(),
            nullcontext()
            if connection.in_transaction
            else SQLiteUnitOfWork(connection).transaction(),
        ):
            scope = None if store._transactions is None else store._transactions._scope
            with repository_write(store, scope):
                return method(store, *args, **kwargs)

    return wrapped
