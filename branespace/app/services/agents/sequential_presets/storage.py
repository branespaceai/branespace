"""Selected persistence for sequential Profile configuration, not execution."""

from contextlib import contextmanager
from dataclasses import dataclass, field

from branespace.app.runtime.storage.selection import (
    FULL_CORE_PROFILE,
    SelectedCoreStorage,
    select_core_storage,
)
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


def sequential_profile_storage_from_selection(selected: SelectedCoreStorage):
    if type(selected) is not SelectedCoreStorage:
        raise CoreStorageUnavailable("Selected Profile storage is unavailable.")
    legacy = selected.binding.profile == FULL_CORE_PROFILE
    return SequentialProfileStorage(selected.conversation_storage(), legacy)


def select_sequential_profile_storage(home, storage_provider=None):
    if storage_provider is not None:
        return SequentialProfileStorage(storage_provider)
    return sequential_profile_storage_from_selection(select_core_storage(resolve_home(home)))


def sequential_preset_storage(home, storage_provider=None):
    if storage_provider is not None:
        return storage_provider
    return select_core_storage(resolve_home(home)).conversation_storage()


@contextmanager
def composition(home, storage_provider=None, *, include_function_tools=False):
    provider = sequential_preset_storage(home, storage_provider)
    completed = False
    try:
        with provider.session() as session:
            yield SequentialAgentRunCompositionPresetService(
                presets=(
                    session.agent_profile_presets
                    if include_function_tools
                    else session.sequential_presets
                ),
                revision_use=session.sequential_revision_use,
                events=session.events,
                transactions=session,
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
