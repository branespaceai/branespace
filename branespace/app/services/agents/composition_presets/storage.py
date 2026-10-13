"""Selected coherent persistence for the existing model-only preset owner."""

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionError

PRESET_STORAGE_ERRORS = (ConversationStorageError, CoreStorageUnavailable, TransactionError)


def preset_storage(home, storage_provider=None):
    if storage_provider is not None:
        return storage_provider
    return select_core_storage(resolve_home(home)).conversation_storage()
