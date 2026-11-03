"""Use the supplied plugin configuration provider or the initialized Core selection."""

from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path

from branespace.app.runtime.storage.selection import selected_storage_scope
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.extensions.configuration import (
    PluginConfigurationProvider,
    PluginConfigurationSession,
    PluginConfigurationStorageError,
)


@contextmanager
def plugin_configuration_storage_scope(
    home: Path | None, provider: PluginConfigurationProvider | None = None
):
    """Borrow an injected facet or own the complete standalone operation."""
    if provider is not None:
        yield provider
        return
    try:
        with selected_storage_scope(resolve_home(home)) as selected:
            yield selected.plugin_configuration_storage()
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
