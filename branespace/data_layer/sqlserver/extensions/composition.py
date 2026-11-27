"""Coherent SQLServer plugin configuration with exact selected admission."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from branespace.data_layer.common.transactions.fact_retention import retain_session_facts
from branespace.data_layer.sqlserver.database.connection import (
    SQLServerCleanupReceipt,
    SQLServerDestination,
)
from branespace.data_layer.sqlserver.extensions.plugin_registry_sources import (
    SQLServerPluginRegistrySourceStore,
)
from branespace.data_layer.sqlserver.extensions.plugins import SQLServerPluginLifecycleStore
from branespace.data_layer.sqlserver.extensions.preparation_changes import (
    SQLServerProfilePreparationChangeReader,
    SQLServerProfilePreparationSessionReader,
)
from branespace.data_layer.sqlserver.extensions.settings import (
    SQLServerPluginSettingsSchemaCurrentReader,
    SQLServerPluginSettingsStore,
)
from branespace.data_layer.sqlserver.runtime.history import SQLServerHistoryReader
from branespace.data_layer.sqlserver.runtime.provider_selection import (
    require_current_session_admission,
)
from branespace.data_layer.sqlserver.substrate.events import SQLServerEventStore
from branespace.data_layer.sqlserver.substrate.settings import SQLServerSettingsStore
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageRevision,
    CoreStorageUnavailable,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionScope, TransactionScopeError


class SQLServerPluginConfigurationSession:
    @property
    def admitted_history(self):
        return self._expected_history

    def __init__(
        self,
        connection,
        expected_store_id,
        *,
        expected_revision=None,
        expected_history=None,
        readonly=False,
    ) -> None:
        self._connection = connection
        self._expected_store_id = expected_store_id
        self._expected_revision = expected_revision
        self._expected_history = expected_history
        self._preparation_snapshot_active = False
        self.transactions = SQLServerUnitOfWork(connection, readonly=readonly)
        self._history = SQLServerHistoryReader(
            connection, self.transactions, expected_store_id=expected_store_id
        )
        self.settings_registry = SQLServerSettingsStore(connection, self.transactions)
        self.registry_sources = SQLServerPluginRegistrySourceStore(connection, self.transactions)
        self.lifecycle = SQLServerPluginLifecycleStore(connection, self.transactions)
        self.settings = SQLServerPluginSettingsStore(connection, self.transactions)
        self.events = SQLServerEventStore(connection, self.transactions)
        self.preparation_changes = SQLServerProfilePreparationSessionReader(
            connection,
            expected_store_id,
            is_snapshot_active=lambda: self._preparation_snapshot_active,
            transactions=self.transactions,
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
        if scope is not None:
            self.transactions.require_active_for_connection(scope, connection=self._connection)
        require_current_session_admission(
            self._connection,
            expected_store_id=self._expected_store_id,
            expected_revision=self._expected_revision,
            expected_history=self._expected_history,
            transactions=self.transactions,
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
        with self.transactions.read_snapshot():
            self._require_selection()
            self._preparation_snapshot_active = True
            try:
                yield
                self._require_read_participants()
                self._require_selection()
            finally:
                self._preparation_snapshot_active = False

    def settings_schema_reader(self, resolver):
        return SQLServerPluginSettingsSchemaCurrentReader(
            connection=self._connection, transactions=self.transactions, resolver=resolver
        )


@dataclass(frozen=True, slots=True)
class SQLServerPluginConfigurationProofProvider:
    destination: SQLServerDestination
    expected_store_id: str
    expected_revision: CoreStorageRevision | None = None
    expected_history: CoreHistoryAdmission | None = None
    connections: object = field(kw_only=True, repr=False, compare=False)

    @property
    def local_changes(self):
        return self.connections.changes

    def preparation_reader(self):
        return SQLServerProfilePreparationChangeReader(
            self.destination,
            self.expected_store_id,
            connections=self.connections,
            expected_revision=self.expected_revision,
            expected_history=self.expected_history,
        )

    @retain_session_facts(
        "sqlserver", owner_attribute="connections", participant_names=("settings",)
    )
    @contextmanager
    def session(self, *, readonly: bool = False) -> Iterator[SQLServerPluginConfigurationSession]:
        cleanup = SQLServerCleanupReceipt()
        try:
            with self.connections.borrow(
                self.destination,
                readonly=readonly,
                expected_revision=self.expected_revision,
                expected_history=self.expected_history,
                cleanup_receipt=cleanup,
            ) as connection:
                admitted = require_current_session_admission(
                    connection,
                    expected_store_id=self.expected_store_id,
                    expected_revision=self.expected_revision,
                    expected_history=self.expected_history,
                )
                session = SQLServerPluginConfigurationSession(
                    connection,
                    self.expected_store_id,
                    expected_revision=self.expected_revision,
                    expected_history=admitted,
                    readonly=readonly,
                )
                session._fact_history = admitted
                session._fact_cleanup_receipt = cleanup
                yield session
        except ConversationStorageError, CoreStorageUnavailable:
            raise PluginConfigurationStorageError(
                "Plugin configuration storage is unavailable."
            ) from None
