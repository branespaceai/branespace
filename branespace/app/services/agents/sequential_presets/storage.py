"""Selected persistence for sequential Profile configuration, not execution."""

from contextlib import contextmanager
from dataclasses import dataclass, field, replace

from branespace.app.runtime.storage.selection import (
    FULL_CORE_PROFILE,
    SelectedCoreStorage,
    close_selected_storage,
    conversation_storage_scope,
    select_core_storage,
)
from branespace.app.services.agents.composition_presets.storage import preset_write_storage
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageError,
    ConversationStorageProvider,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionError,
    TransactionOutcomeUnknownError,
)
from branespace.kernel.services.composition_presets.sequential_agent_run import (
    SequentialAgentRunCompositionPresetService,
)

SEQUENTIAL_PRESET_STORAGE_ERRORS = (
    ConversationStorageError,
    CoreStorageUnavailable,
    TransactionError,
)


@dataclass(frozen=True, slots=True, repr=False)
class SequentialProfileStorage:
    """Host-owned read compatibility; no execution or provider admission."""

    provider: ConversationStorageProvider = field(repr=False, compare=False)
    _legacy_local_reads_allowed: bool = False
    _owned_storage: SelectedCoreStorage | None = field(default=None, repr=False, compare=False)

    def close(self):
        if self._owned_storage is not None:
            self._owned_storage.close()

    def __enter__(self):
        return self

    def __exit__(self, kind, error, traceback):
        if self._owned_storage is not None:
            close_selected_storage(self._owned_storage, error=error)


def sequential_profile_storage_from_selection(selected: SelectedCoreStorage):
    if type(selected) is not SelectedCoreStorage:
        raise CoreStorageUnavailable("Selected Profile storage is unavailable.")
    legacy = selected.binding.profile == FULL_CORE_PROFILE
    return SequentialProfileStorage(selected.conversation_storage(), legacy)


def select_sequential_profile_storage(home, storage_provider=None):
    if storage_provider is not None:
        return SequentialProfileStorage(storage_provider)
    selected = select_core_storage(resolve_home(home))
    try:
        return replace(sequential_profile_storage_from_selection(selected), _owned_storage=selected)
    except BaseException as error:
        close_selected_storage(selected, error=error)
        raise


@contextmanager
def sequential_preset_storage_scope(home, storage_provider=None):
    with conversation_storage_scope(home, storage_provider) as provider:
        yield provider


@contextmanager
def composition(home, storage_provider=None, *, include_function_tools=False):
    with preset_write_storage(home, storage_provider) as storage:
        completed = False
        try:
            with storage.provider.session() as session:
                yield SequentialAgentRunCompositionPresetService(
                    presets=(
                        session.agent_profile_presets
                        if include_function_tools
                        else session.sequential_presets
                    ),
                    revision_use=session.sequential_revision_use,
                    events=session.events,
                    transactions=storage.transactions(session),
                )
                completed = True
        except TransactionOutcomeUnknownError:
            raise
        except Exception:
            if completed:
                raise TransactionOutcomeUnknownError(
                    "Sequential Profile acknowledgement is unavailable."
                ) from None
            raise
