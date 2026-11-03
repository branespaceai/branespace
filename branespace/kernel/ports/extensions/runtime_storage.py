"""Selected persistence for real runtime activation and publication.

The distinct entrypoint keeps a configuration-only proof from implicitly
claiming activation support. It does not imply full Core backend eligibility.
"""

from contextlib import AbstractContextManager
from typing import Protocol

from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageSession
from branespace.kernel.ports.extensions.configuration import PluginConfigurationSession
from branespace.kernel.ports.extensions.plugins import PluginRuntimeCatalogFacts
from branespace.kernel.ports.extensions.preparation_changes import ProfilePreparationChangeReader


class PluginRuntimeStorageSession(ConversationStorageSession, PluginConfigurationSession, Protocol):
    pass


class PluginRuntimeStorageProvider(Protocol):
    def runtime_catalog_facts(
        self, *, expected_history: CoreHistoryAdmission | None = None
    ) -> PluginRuntimeCatalogFacts:
        """Read current inventory under captured selection; return after cleanup.

        The provider's admitted revision/identity or expected_history names the
        selection. This operation does not discover or select a database.
        """
        ...

    def runtime_session(
        self, *, readonly: bool = False
    ) -> AbstractContextManager[PluginRuntimeStorageSession]: ...

    def session(
        self, *, readonly: bool = False, wait_for_locks: bool = True
    ) -> AbstractContextManager[PluginRuntimeStorageSession]: ...

    def preparation_reader(self) -> ProfilePreparationChangeReader: ...
