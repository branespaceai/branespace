"""Plugin lifecycle and settings participants share one native SQLite session."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    DatabaseSessionError,
    SQLiteDatabaseSessionFactory,
)
from branespace.data_layer.sqlite.extensions.plugin_registry_sources.store import (
    SQLitePluginRegistrySourceStore,
)
from branespace.data_layer.sqlite.extensions.plugin_settings.schema_current import (
    SQLitePluginSettingsSchemaCurrentReader,
)
from branespace.data_layer.sqlite.extensions.plugin_settings.store import SQLitePluginSettingsStore
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryReader
from branespace.data_layer.sqlite.runtime.initialization import require_core_store_identity
from branespace.data_layer.sqlite.runtime.provider_selection import require_selected_revision
from branespace.data_layer.sqlite.substrate.events.profile_preparation_changes import (
    SQLiteProfilePreparationChangeReader,
    SQLiteProfilePreparationSessionReader,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.settings.store import SQLiteSettingsStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageRevision,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScope,
    TransactionScopeError,
)


class SQLitePluginConfigurationSession:
    @property
    def admitted_history(self):
        return self._expected_history

    def __init__(
        self, connection, expected_identity=None, expected_revision=None, *, expected_history=None
    ) -> None:
        self._connection = connection
        self._expected_identity = expected_identity
        self._expected_revision = expected_revision
        self._expected_history = expected_history
        self._preparation_snapshot_active = False
        self.transactions = SQLiteUnitOfWork(connection)
        self._history = SQLiteHistoryReader(connection, self.transactions)
        self.settings_registry = SQLiteSettingsStore(connection)
        self.registry_sources = SQLitePluginRegistrySourceStore(connection)
        self.lifecycle = SQLitePluginLifecycleStore(connection)
        self.settings = SQLitePluginSettingsStore(connection)
        self.events = SQLiteEventStore(connection)
        self.preparation_changes = SQLiteProfilePreparationSessionReader(
            connection,
            is_snapshot_active=lambda: self._preparation_snapshot_active,
            transactions=self.transactions,
            expected_identity=expected_identity,
            expected_revision=expected_revision,
            expected_history=expected_history,
        )

    @property
    def history(self):
        return self._history

    def require_participants(self, scope: TransactionScope) -> None:
        for participant in (
            self._history,
            self.lifecycle,
            self.settings,
            self.events,
            self.preparation_changes,
            self.registry_sources,
            self.settings_registry,
        ):
            self.transactions.require_active_for_connection(
                scope, connection=participant._connection
            )
        self._require_selection(scope=scope)

    def _require_selection(self, *, scope=None):
        if self._expected_identity is not None:
            require_core_store_identity(self._connection, self._expected_identity)
        if self._expected_revision is not None:
            require_selected_revision(
                self._connection, self._expected_revision, expected_history=self._expected_history
            )
        if any(
            value is not None
            for value in (self._expected_identity, self._expected_revision, self._expected_history)
        ):
            self._history.require_current(self._expected_history, scope=scope)

    def require_active(self, scope: TransactionScope) -> None:
        self.require_participants(scope)

    @contextmanager
    def transaction(self) -> Iterator[TransactionScope]:
        with self.transactions.transaction() as scope:
            self.require_participants(scope)
            yield scope
            self.require_participants(scope)

    def _require_read_participants(self):
        for participant in (
            self._history,
            self.lifecycle,
            self.settings,
            self.events,
            self.preparation_changes,
            self.registry_sources,
            self.settings_registry,
        ):
            if participant._connection is not self._connection:
                raise TransactionScopeError("Read participant belongs to another storage session.")

    @contextmanager
    def read_snapshot(self):
        self._require_read_participants()
        with sqlite_read_snapshot(self._connection):
            self._require_selection()
            self._preparation_snapshot_active = True
            try:
                yield
                self._require_read_participants()
                self._require_selection()
            finally:
                self._preparation_snapshot_active = False

    def settings_schema_reader(self, resolver):
        return SQLitePluginSettingsSchemaCurrentReader(
            connection=self._connection, resolver=resolver
        )


@dataclass(frozen=True, slots=True)
class SQLitePluginConfigurationProvider:
    path: Path
    expected_identity: CoreStoreIdentity | None = None
    expected_revision: CoreStorageRevision | None = None
    expected_history: CoreHistoryAdmission | None = None

    def preparation_reader(self):
        return SQLiteProfilePreparationChangeReader(
            self.path,
            expected_identity=self.expected_identity,
            expected_revision=self.expected_revision,
            expected_history=self.expected_history,
        )

    @contextmanager
    def session(self, *, readonly: bool = False) -> Iterator[SQLitePluginConfigurationSession]:
        sessions = SQLiteDatabaseSessionFactory(self.path)
        primary_unknown = None
        try:
            with sessions.readonly() if readonly else sessions.existing() as connection:
                with sqlite_read_snapshot(connection):
                    identity = self.expected_identity
                    if identity is None:
                        identity = (
                            SQLiteHistoryReader(connection, SQLiteUnitOfWork(connection))
                            .require_current(self.expected_history)
                            .identity
                        )
                    session = SQLitePluginConfigurationSession(
                        connection,
                        identity,
                        self.expected_revision,
                        expected_history=self.expected_history,
                    )
                    session._require_selection()
                try:
                    yield session
                except TransactionOutcomeUnknownError as exc:
                    primary_unknown = exc
                    raise
        except DatabaseSessionError, CoreStorageUnavailable:
            if primary_unknown is not None:
                # Failed connection cleanup must not erase uncertain custody.
                raise primary_unknown from None
            raise PluginConfigurationStorageError(
                "Plugin configuration storage is unavailable."
            ) from None
