"""Use the supplied plugin configuration provider or the initialized Core selection."""

from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.extensions.configuration import (
    PluginConfigurationProvider,
    PluginConfigurationSession,
    PluginConfigurationStorageError,
)


def plugin_configuration_storage(
    home: Path | None, provider: PluginConfigurationProvider | None = None
) -> PluginConfigurationProvider:
    if provider is not None:
        return provider
    try:
        return select_core_storage(resolve_home(home)).plugin_configuration_storage()
    except CoreStorageUnavailable as exc:
        raise PluginConfigurationStorageError("Selected plugin storage is unavailable.") from exc


class ValidatedConfigurationTransactions:
    """Perform a lifecycle precondition under the session's serialized write gate."""

    def __init__(self, session: PluginConfigurationSession, validate: Callable[[], None]):
        self._session = session
        self._validate = validate

    @contextmanager
    def transaction(self):
        with self._session.transaction() as scope:
            self._validate()
            yield scope
