"""Selected coherent sessions for the embedding-target preset owner."""

from contextlib import contextmanager

from branespace.app.runtime.storage.selection import conversation_storage_scope
from branespace.app.services.agents.composition_presets.storage import preset_write_storage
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


@contextmanager
def embedding_preset_read_session(home, storage_provider=None):
    with (
        conversation_storage_scope(home, storage_provider) as provider,
        provider.session(readonly=True) as session,
        session.read_snapshot(),
    ):
        yield session


@contextmanager
def embedding_preset_composition(home, storage_provider=None):
    with preset_write_storage(home, storage_provider) as storage:
        completed = False
        try:
            with storage.provider.session() as session:
                yield ModelEmbeddingTargetPresetService(
                    presets=session.embedding_presets,
                    events=session.events,
                    transactions=storage.transactions(session),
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
