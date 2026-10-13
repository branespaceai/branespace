"""Retain selected configuration and host-owned full foundation admission."""

from dataclasses import dataclass, field

from branespace.app.runtime.storage.selection import (
    FULL_CORE_PROFILE,
    SelectedCoreStorage,
    select_core_storage,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider

from .command_errors import OnboardingCommandError


@dataclass(frozen=True, slots=True)
class OnboardingStorage:
    provider: ConversationStorageProvider = field(repr=False, compare=False)
    _full_apply_allowed: bool = False

    def require_full_apply(self):
        if not self._full_apply_allowed:
            raise OnboardingCommandError(
                "The selected storage does not yet support complete foundation onboarding.",
                failure_code="onboarding_storage_unavailable",
            )


def select_onboarding_storage(home, storage_provider=None):
    if storage_provider is not None:
        return OnboardingStorage(storage_provider)
    return onboarding_storage_from_selection(select_core_storage(resolve_home(home)))


def onboarding_storage_from_selection(selected: SelectedCoreStorage):
    if type(selected) is not SelectedCoreStorage:
        raise OnboardingCommandError(
            "Onboarding storage selection is unavailable.",
            failure_code="onboarding_storage_unavailable",
        )
    allowed = selected.binding.profile == FULL_CORE_PROFILE
    return OnboardingStorage(selected.conversation_storage(), allowed)
