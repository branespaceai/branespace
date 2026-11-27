"""Coherent MySQL plugin configuration with exact selected admission."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from branespace.data_layer.common.transactions.fact_retention import retain_session_facts
from branespace.data_layer.mysql.database.connection import MySQLCleanupReceipt, MySQLDestination
from branespace.data_layer.mysql.extensions.plugin_registry_sources import (
    MySQLPluginRegistrySourceStore,
)
from branespace.data_layer.mysql.extensions.plugins import MySQLPluginLifecycleStore
from branespace.data_layer.mysql.extensions.preparation_changes import (
    MySQLProfilePreparationChangeReader,
    MySQLProfilePreparationSessionReader,
)
from branespace.data_layer.mysql.extensions.settings import (
    MySQLPluginSettingsSchemaCurrentReader,
    MySQLPluginSettingsStore,
)
from branespace.data_layer.mysql.runtime.history import MySQLHistoryReader
from branespace.data_layer.mysql.runtime.provider_selection import require_current_session_admission
from branespace.data_layer.mysql.substrate.events import MySQLEventStore
from branespace.data_layer.mysql.substrate.settings import MySQLSettingsStore
from branespace.data_layer.mysql.transactions.connections import runtime_session
from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageRevision,
    CoreStorageUnavailable,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionScope, TransactionScopeError


class MySQLPluginConfigurationSession:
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
        transactions=None,
    ) -> None:
        self._connection = connection
        self._expected_store_id = expected_store_id
        self._expected_revision = expected_revision
        self._expected_history = expected_history
        self._preparation_snapshot_active = False
        self.transactions = (
            transactions
            if transactions is not None
            else MySQLUnitOfWork(connection, readonly=readonly)
        )
        self._history = MySQLHistoryReader(
            connection, self.transactions, expected_store_id=expected_store_id
        )
        self.settings_registry = MySQLSettingsStore(connection, self.transactions)
        self.registry_sources = MySQLPluginRegistrySourceStore(connection, self.transactions)
        self.lifecycle = MySQLPluginLifecycleStore(connection, self.transactions)
        self.settings = MySQLPluginSettingsStore(connection, self.transactions)
        self.events = MySQLEventStore(connection, self.transactions)
        self.preparation_changes = MySQLProfilePreparationSessionReader(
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
        return MySQLPluginSettingsSchemaCurrentReader(
            connection=self._connection, transactions=self.transactions, resolver=resolver
        )


@dataclass(frozen=True, slots=True)
class MySQLPluginConfigurationProofProvider:
    destination: MySQLDestination
    expected_store_id: str
    expected_revision: CoreStorageRevision | None = None
    expected_history: CoreHistoryAdmission | None = None
    resources: object = field(default=None, repr=False, compare=False)

    @property
    def local_changes(self):
        return None if self.resources is None else self.resources.changes

    def preparation_reader(self):
        return MySQLProfilePreparationChangeReader(
            self.destination,
            self.expected_store_id,
            expected_revision=self.expected_revision,
            expected_history=self.expected_history,
            resources=self.resources,
        )

    @retain_session_facts("mysql", owner_attribute="resources", participant_names=("settings",))
    @contextmanager
    def session(self, *, readonly: bool = False) -> Iterator[MySQLPluginConfigurationSession]:
        cleanup = MySQLCleanupReceipt()
        try:
            with runtime_session(
                self.destination,
                resources=self.resources,
                readonly=readonly,
                cleanup_receipt=cleanup,
                expected_revision=self.expected_revision,
                expected_history=self.expected_history,
            ) as (
                connection,
                transactions,
            ):
                admitted = require_current_session_admission(
                    connection,
                    expected_store_id=self.expected_store_id,
                    expected_revision=self.expected_revision,
                    expected_history=self.expected_history,
                    transactions=transactions,
                )
                session = MySQLPluginConfigurationSession(
                    connection,
                    self.expected_store_id,
                    expected_revision=self.expected_revision,
                    expected_history=admitted,
                    readonly=readonly,
                    transactions=transactions,
                )
                session._fact_history = admitted
                session._fact_cleanup_receipt = cleanup
                yield session
        except ConversationStorageError, CoreStorageUnavailable:
            raise PluginConfigurationStorageError(
                "Plugin configuration storage is unavailable."
            ) from None
