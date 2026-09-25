"""Lock ordering for sequential admission, callback and terminal transactions."""

from collections.abc import Iterator
from contextlib import contextmanager

from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
from branespace.kernel.ports.substrate.transactions import (
    ScopedTransactionManager,
    TransactionScope,
)


@contextmanager
def runtime_currentness_transaction(
    transactions: ScopedTransactionManager,
) -> Iterator[TransactionScope]:
    """Keep Core's writer free while waiting for a retained plugin callback.

    Currentness can execute registration and resource/options resolvers. The
    gate must precede BEGIN and remain held through COMMIT or ROLLBACK. The
    original manager still owns scope issuance and uncertain-outcome evidence.
    Provider effects remain outside this transaction.
    """
    with plugin_runtime_callback_gate(), transactions.transaction() as scope:
        yield scope
