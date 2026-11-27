"""Coherent PostgreSQL plugin configuration with exact selected admission."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from branespace.data_layer.common.transactions.fact_retention import retain_session_facts
from branespace.data_layer.postgresql.database.connection import (
    PostgreSQLCleanupReceipt,
    PostgreSQLDestination,
    runtime_connection,
)
from branespace.data_layer.postgresql.extensions.plugin_registry_sources import (
    PostgreSQLPluginRegistrySourceStore,
)
from branespace.data_layer.postgresql.extensions.plugins import PostgreSQLPluginLifecycleStore
from branespace.data_layer.postgresql.extensions.preparation_changes import (
    PostgreSQLProfilePreparationChangeReader,
    PostgreSQLProfilePreparationSessionReader,
)
from branespace.data_layer.postgresql.extensions.settings import (
    PostgreSQLPluginSettingsSchemaCurrentReader,
    PostgreSQLPluginSettingsStore,
)
from branespace.data_layer.postgresql.runtime.history import PostgreSQLHistoryReader
from branespace.data_layer.postgresql.runtime.provider_selection import (
    require_current_session_admission,
)
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
from branespace.data_layer.postgresql.substrate.settings import PostgreSQLSettingsStore
from branespace.data_layer.postgresql.transactions.unit_of_work import (
    PostgreSQLUnitOfWork,
    postgresql_read_snapshot,
)
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageRevision,
    CoreStorageUnavailable,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionScope, TransactionScopeError


class PostgreSQLPluginConfigurationSession:
    @property
    def admitted_history(self):
        return self._expected_history

    def __init__(
        self, connection, expected_store_id, *, expected_revision=None, expected_history=None
    ) -> None:
        self._connection = connection
        self._expected_store_id = expected_store_id
        self._expected_revision = expected_revision
        self._expected_history = expected_history
        self._preparation_snapshot_active = False
        self.transactions = PostgreSQLUnitOfWork(connection)
        self._history = PostgreSQLHistoryReader(
            connection, self.transactions, expected_store_id=expected_store_id
        )
        self.settings_registry = PostgreSQLSettingsStore(connection, self.transactions)
        self.registry_sources = PostgreSQLPluginRegistrySourceStore(connection, self.transactions)
        self.lifecycle = PostgreSQLPluginLifecycleStore(connection, self.transactions)
        self.settings = PostgreSQLPluginSettingsStore(connection, self.transactions)
        self.events = PostgreSQLEventStore(connection, self.transactions)
        self.preparation_changes = PostgreSQLProfilePreparationSessionReader(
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
        with postgresql_read_snapshot(self._connection, transactions=self.transactions):
            self._require_selection()
            self._preparation_snapshot_active = True
            try:
                yield
                self._require_read_participants()
                self._require_selection()
            finally:
                self._preparation_snapshot_active = False

    def settings_schema_reader(self, resolver):
        return PostgreSQLPluginSettingsSchemaCurrentReader(
            connection=self._connection, transactions=self.transactions, resolver=resolver
        )


@dataclass(frozen=True, slots=True)
class PostgreSQLPluginConfigurationProofProvider:
    destination: PostgreSQLDestination
    expected_store_id: str
    expected_revision: CoreStorageRevision | None = None
    expected_history: CoreHistoryAdmission | None = None
    connection_owner: object = field(default=None, repr=False, compare=False)

    @property
    def local_changes(self):
        return None if self.connection_owner is None else self.connection_owner.changes

    def preparation_reader(self):
        return PostgreSQLProfilePreparationChangeReader(
            self.destination,
            self.expected_store_id,
            expected_revision=self.expected_revision,
            expected_history=self.expected_history,
            connection_owner=self.connection_owner,
        )

    @retain_session_facts("postgresql", participant_names=("settings",))
    @contextmanager
    def session(self, *, readonly: bool = False) -> Iterator[PostgreSQLPluginConfigurationSession]:
        try:
            cleanup = PostgreSQLCleanupReceipt()
            with runtime_connection(
                self.destination,
                readonly=readonly,
                connection_owner=self.connection_owner,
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
                session = PostgreSQLPluginConfigurationSession(
                    connection,
                    self.expected_store_id,
                    expected_revision=self.expected_revision,
                    expected_history=admitted,
                )
                cleanup.retirement = session.transactions.retire
                session._fact_history = admitted
                session._fact_cleanup_receipt = cleanup
                yield session
        except ConversationStorageError, CoreStorageUnavailable:
            raise PluginConfigurationStorageError(
                "Plugin configuration storage is unavailable."
            ) from None
