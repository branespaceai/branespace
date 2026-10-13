"""Selected persistence for real runtime activation and publication.

The distinct entrypoint keeps a configuration-only proof from implicitly
claiming activation support. It does not imply full Core backend eligibility.
"""

from contextlib import AbstractContextManager
from typing import Protocol

from branespace.kernel.ports.agents.conversation_storage import ConversationStorageSession
from branespace.kernel.ports.extensions.configuration import PluginConfigurationSession
from branespace.kernel.ports.extensions.preparation_changes import ProfilePreparationChangeReader


class PluginRuntimeStorageSession(ConversationStorageSession, PluginConfigurationSession, Protocol):
    pass


class PluginRuntimeStorageProvider(Protocol):
    def runtime_session(
        self, *, readonly: bool = False
    ) -> AbstractContextManager[PluginRuntimeStorageSession]: ...

    def session(
        self, *, readonly: bool = False, wait_for_locks: bool = True
    ) -> AbstractContextManager[PluginRuntimeStorageSession]: ...

    def preparation_reader(self) -> ProfilePreparationChangeReader: ...
