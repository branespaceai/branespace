"""Selected coherent persistence for the existing model-only preset owner."""

from contextlib import contextmanager

from branespace.app.runtime.storage.selection import conversation_storage_scope
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionError

PRESET_STORAGE_ERRORS = (ConversationStorageError, CoreStorageUnavailable, TransactionError)


@contextmanager
def preset_storage_scope(home, storage_provider=None):
    with conversation_storage_scope(home, storage_provider) as provider:
        yield provider


class _PresetTransactionReceipt:
    """Observe the actual transaction exit used by the three preset services."""

    def __init__(self, transactions):
        self._transactions = transactions
        self.acknowledged = False

    @contextmanager
    def transaction(self):
        self.acknowledged = False
        with self._transactions.transaction() as scope:
            yield scope
        self.acknowledged = True


class _PresetWriteStorage:
    def __init__(self, provider):
        self.provider = provider
        self._receipt = None

    def transactions(self, manager):
        self._receipt = _PresetTransactionReceipt(manager)
        return self._receipt

    @property
    def acknowledged(self):
        return self._receipt is not None and self._receipt.acknowledged


@contextmanager
def preset_write_storage(home, storage_provider=None):
    """Keep owner closure outside session/transaction outcome classification."""
    from branespace.app.runtime.storage.selection import (
        close_selected_storage,
        report_storage_cleanup_failure,
        select_core_storage,
    )
    from branespace.bootstrap.home.paths import resolve_home

    selected = None
    try:
        if storage_provider is None:
            selected = select_core_storage(resolve_home(home))
            storage_provider = selected.conversation_storage()
        storage = _PresetWriteStorage(storage_provider)
        yield storage
    except BaseException as error:
        if selected is not None:
            close_selected_storage(selected, error=error)
        raise
    else:
        if selected is not None:
            try:
                selected.close()
            except BaseException:
                if not storage.acknowledged:
                    raise
                report_storage_cleanup_failure()
