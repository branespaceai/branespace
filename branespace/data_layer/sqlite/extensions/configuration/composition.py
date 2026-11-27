"""Plugin lifecycle and settings participants share one native SQLite session."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from branespace.data_layer.common.transactions.fact_retention import retain_session_facts
from branespace.data_layer.sqlite.database.manager import (
    DatabaseSessionError,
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
from branespace.data_layer.sqlite.runtime.provider_selection import (
    require_current_session_admission,
)
from branespace.data_layer.sqlite.substrate.events.profile_preparation_changes import (
    SQLiteProfilePreparationChangeReader,
    SQLiteProfilePreparationSessionReader,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.settings.store import SQLiteSettingsStore
from branespace.data_layer.sqlite.transactions.resources import (
    ordinary_connection,
)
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
        self._require_read_participants()
        self.transactions.require_active_for_connection(scope, connection=self._connection)
        self._require_selection(scope=scope)

    def _require_selection(self, *, scope=None):
        if any(
            value is not None
            for value in (self._expected_identity, self._expected_revision, self._expected_history)
        ):
            require_current_session_admission(
                self._connection,
                expected_identity=self._expected_identity,
                expected_revision=self._expected_revision,
                expected_history=self._expected_history,
                transactions=self.transactions,
                scope=scope,
            )
            if scope is not None:
                self._fact_admitted_scope = scope

    def require_active(self, scope: TransactionScope) -> None:
        self.require_participants(scope)

    @contextmanager
    def transaction(self) -> Iterator[TransactionScope]:
        with self.transactions.transaction() as scope:
            self.require_participants(scope)
            yield scope
            self.require_participants(scope)

    def _participants(self):
        return (
            self._history,
            self.lifecycle,
            self.settings,
            self.events,
            self.preparation_changes,
            self.registry_sources,
            self.settings_registry,
        )

    def _require_read_participants(self):
        if self.transactions._retired:
            raise TransactionScopeError("The SQLite storage session is no longer active.")
        for participant in self._participants():
            if participant._connection is not self._connection:
                raise TransactionScopeError("Read participant belongs to another storage session.")

    def require_coherent_read(self):
        self._require_read_participants()
        if not self._connection.in_transaction:
            raise TransactionScopeError("Read joins require this session's active snapshot.")

    @contextmanager
    def read_snapshot(self):
        self._require_read_participants()
        with (
            sqlite_read_snapshot(self._connection, transactions=self.transactions),
            self.transactions.observed_snapshot(),
        ):
            self._require_selection()
            self._preparation_snapshot_active = True
            try:
                yield
                self._require_read_participants()
                self._require_selection()
            finally:
                self._preparation_snapshot_active = False

    def settings_schema_reader(self, resolver):
        self._require_read_participants()
        return SQLitePluginSettingsSchemaCurrentReader(
            connection=self._connection, resolver=resolver
        )


@dataclass(frozen=True, slots=True)
class SQLitePluginConfigurationProvider:
    path: Path
    expected_identity: CoreStoreIdentity | None = None
    expected_revision: CoreStorageRevision | None = None
    expected_history: CoreHistoryAdmission | None = None
    connection_owner: object = field(default=None, repr=False, compare=False)

    @property
    def local_changes(self):
        return None if self.connection_owner is None else self.connection_owner.changes

    def runtime_catalog_facts(self, *, expected_history=None):
        from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
            SQLiteConversationStorageProvider,
        )

        return SQLiteConversationStorageProvider(
            self.path,
            self.expected_identity,
            self.expected_revision,
            self.expected_history,
            self.connection_owner,
        ).runtime_catalog_facts(expected_history=expected_history)

    def preparation_reader(self):
        return SQLiteProfilePreparationChangeReader(
            self.path,
            expected_identity=self.expected_identity,
            expected_revision=self.expected_revision,
            expected_history=self.expected_history,
            connection_owner=self.connection_owner,
        )

    @retain_session_facts("sqlite", participant_names=("settings",))
    @contextmanager
    def session(self, *, readonly: bool = False) -> Iterator[SQLitePluginConfigurationSession]:
        primary_unknown = None
        retirement = []
        try:
            with ordinary_connection(
                self.path,
                owner=self.connection_owner,
                readonly=readonly,
                retirement=retirement,
                expected_identity=self.expected_identity,
                expected_revision=self.expected_revision,
                expected_history=self.expected_history,
            ) as connection:
                with sqlite_read_snapshot(connection):
                    admitted = require_current_session_admission(
                        connection,
                        expected_identity=self.expected_identity,
                        expected_revision=self.expected_revision,
                        expected_history=self.expected_history,
                    )
                    session = SQLitePluginConfigurationSession(
                        connection,
                        admitted.identity,
                        self.expected_revision,
                        expected_history=admitted,
                    )
                    session._require_read_participants()
                session._fact_history = admitted
                retirement.append(session.transactions)
                try:
                    yield session
                except TransactionOutcomeUnknownError as exc:
                    primary_unknown = exc
                    raise
        except DatabaseSessionError, CoreStorageUnavailable, sqlite3.Error:
            if primary_unknown is not None:
                # Failed connection cleanup must not erase uncertain custody.
                raise primary_unknown from None
            raise PluginConfigurationStorageError(
                "Plugin configuration storage is unavailable."
            ) from None
