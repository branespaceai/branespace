"""Selected coherent sessions for the embedding-target preset owner."""

from contextlib import contextmanager

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import (
    TransactionError,
    TransactionOutcomeUnknownError,
)
from branespace.kernel.services.composition_presets.embedding_target import (
    ModelEmbeddingTargetPresetService,
)

EMBEDDING_PRESET_STORAGE_ERRORS = (
    CoreStorageUnavailable,
    ConversationStorageError,
    TransactionError,
)


def select_embedding_preset_storage(home, storage_provider=None):
    if storage_provider is not None:
        return storage_provider
    return select_core_storage(resolve_home(home)).conversation_storage()


@contextmanager
def embedding_preset_read_session(home, storage_provider=None):
    provider = select_embedding_preset_storage(home, storage_provider)
    with provider.session(readonly=True) as session, session.read_snapshot():
        yield session


@contextmanager
def embedding_preset_composition(home, storage_provider=None):
    provider = select_embedding_preset_storage(home, storage_provider)
    completed = False
    try:
        with provider.session() as session:
            yield ModelEmbeddingTargetPresetService(
                presets=session.embedding_presets,
                events=session.events,
                transactions=session,
            )
            completed = True
    except TransactionOutcomeUnknownError:
        raise
    except Exception as exc:
        if completed:
            raise TransactionOutcomeUnknownError(
                "Embedding preset acknowledgement is unavailable."
            ) from exc
        raise
