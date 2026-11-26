"""Startup SQLServer composition, initialization and readiness; ordinary reads never do DDL."""

from branespace.data_layer.sqlserver.database.connection import open_connection
from branespace.data_layer.sqlserver.database.migrations import require_migration_history
from branespace.data_layer.sqlserver.database.schema import initialize_sqlserver_core
from branespace.data_layer.sqlserver.runtime.identity import inspect_core_identity
from branespace.data_layer.sqlserver.transactions.ownership import (
    SQLServerRuntimeConnections,
    close_owners,
)
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError


class SQLServerCoreStorageBootstrap:
    def __init__(self, destination):
        self._destination = destination

    def initialize(self, identity):
        try:
            return initialize_sqlserver_core(self._destination, identity)
        except ConversationStorageError:
            raise CoreStorageUnavailable(
                "Selected Core initialization requires recovery."
            ) from None

    def require_ready(self, identity):
        try:
            with open_connection(self._destination) as connection:
                transactions = SQLServerUnitOfWork(connection, readonly=True)
                with transactions.read_snapshot():
                    require_migration_history(connection, complete=True)
                    actual = inspect_core_identity(
                        connection, transactions, expected_store_id=identity.store_id
                    )
                    if actual != identity:
                        raise CoreStorageUnavailable(
                            "SQLServer namespace differs from its admitted identity."
                        )
        except ConversationStorageError:
            raise CoreStorageUnavailable("Selected Core storage requires recovery.") from None


def compose_core_storage(context):
    from functools import partial

    from branespace.data_layer.sqlserver.agents.composition.session import (
        SQLServerConversationProofProvider,
    )
    from branespace.data_layer.sqlserver.database.destination import SQLServerCoreDestination
    from branespace.data_layer.sqlserver.database.migrations import manifest_digest
    from branespace.data_layer.sqlserver.extensions.composition import (
        SQLServerPluginConfigurationProofProvider,
    )
    from branespace.data_layer.sqlserver.extensions.record_preparation import (
        SQLServerRecordSchemaMaintenance,
    )
    from branespace.data_layer.sqlserver.governance.identity.browser_bindings import (
        SQLServerLocalShellBrowserBindingStore,
    )
    from branespace.data_layer.sqlserver.runtime.personal import (
        SQLServerPersonalCoreBackup,
        SQLServerPersonalCoreStorageBootstrap,
        backup_for_update,
    )
    from branespace.data_layer.sqlserver.runtime.privileges import probe_initialization_credentials
    from branespace.data_layer.sqlserver.runtime.restoration import SQLServerPersonalCoreRestoration
    from branespace.data_layer.sqlserver.substrate.statistics import SQLServerNativeStatsRepository
    from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
    from branespace.plugin_api.infrastructure.core_storage_v1 import (
        CoreStorageServices,
    )

    if type(context.destination) is not bytes:
        raise CoreStorageUnavailable("SQLServer requires canonical destination coordinates.")
    target = SQLServerCoreDestination.from_bytes(context.destination)
    vault, revision = (context.credentials, context.revision)
    runtime, operator = (target.runtime(vault), target.operator(vault))
    connections = SQLServerRuntimeConnections(
        runtime, expected_revision=revision, expected_history=context.history
    )
    bootstrap = SQLServerPersonalCoreStorageBootstrap(
        operator, runtime, expected_history=context.history
    )
    provider = SQLServerConversationProofProvider(
        runtime,
        revision.identity.store_id,
        expected_revision=revision,
        expected_history=context.history,
        connections=connections,
    )
    return CoreStorageServices(
        bootstrap=bootstrap,
        conversations=provider,
        configuration=SQLServerPluginConfigurationProofProvider(
            runtime,
            revision.identity.store_id,
            expected_revision=revision,
            expected_history=context.history,
            connections=connections,
        ),
        statistics=SQLServerNativeStatsRepository(
            runtime,
            stats_reader=provider,
            expected_identity=revision.identity,
            expected_revision=revision,
            expected_history=context.history,
            connections=connections,
        ),
        browser_bindings=SQLServerLocalShellBrowserBindingStore(
            runtime,
            revision.identity.store_id,
            expected_revision=revision,
            expected_history=context.history,
            connections=connections,
        ),
        probe_initialization=partial(probe_initialization_credentials, operator, runtime),
        require_revision=partial(bootstrap.require_revision, revision),
        migration_digest=manifest_digest,
        require_maintenance_target=partial(bootstrap.require_maintenance_target, revision.identity),
        maintain=bootstrap.maintain,
        inspect_maintenance=bootstrap.inspect_maintenance,
        backup=SQLServerPersonalCoreBackup(operator, runtime, revision),
        backup_for_update=partial(
            backup_for_update, operator, runtime, revision, expected_history=context.history
        ),
        restoration=SQLServerPersonalCoreRestoration(operator, runtime, revision),
        record_schemas=SQLServerRecordSchemaMaintenance(
            operator, runtime, revision, expected_history=context.history
        ),
        location=f"{target.host}:{target.port}/{target.database}/{target.namespace}",
        close=connections.close,
    )


def compose_managed_core_storage(context):
    from functools import partial

    from branespace.data_layer.sqlserver.agents.composition.session import (
        SQLServerConversationProofProvider,
    )
    from branespace.data_layer.sqlserver.database.destination import SQLServerCoreDestination
    from branespace.data_layer.sqlserver.runtime.maintenance import (
        SQLServerManagedStorageMaintenance,
    )
    from branespace.data_layer.sqlserver.runtime.namespace import SQLServerManagedNamespace
    from branespace.data_layer.sqlserver.runtime.privileges import probe_initialization_credentials
    from branespace.data_layer.sqlserver.runtime.restoration import (
        SQLServerManagedStorageRestoration,
    )
    from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
    from branespace.plugin_api.infrastructure.managed_storage_v1 import (
        ManagedCoreStorageServices,
    )

    if type(context.destination) is not bytes:
        raise CoreStorageUnavailable("SQLServer requires canonical destination coordinates.")
    target = SQLServerCoreDestination.from_bytes(context.destination)
    if target.transport != "tls":
        raise CoreStorageUnavailable("Managed database connections require verified TLS.")
    revision, history = (context.revision, context.history)
    runtime, operator = (target.runtime(context.credentials), target.operator(context.credentials))
    connections = SQLServerRuntimeConnections(
        runtime, expected_revision=revision, expected_history=context.history
    )
    operator_connections = SQLServerRuntimeConnections(
        operator, retain=False, expected_revision=revision, expected_history=history
    )
    return ManagedCoreStorageServices(
        bootstrap=SQLServerCoreStorageBootstrap(operator),
        runtime=SQLServerConversationProofProvider(
            runtime,
            revision.identity.store_id,
            expected_revision=revision,
            expected_history=history,
            connections=connections,
        ),
        operator=SQLServerConversationProofProvider(
            operator,
            revision.identity.store_id,
            expected_revision=revision,
            expected_history=history,
            connections=operator_connections,
        ),
        namespace=SQLServerManagedNamespace(
            operator,
            runtime,
            expected_store_id=revision.identity.store_id,
            expected_identity=revision.identity,
            expected_revision=revision,
            expected_history=history,
        ),
        maintenance=SQLServerManagedStorageMaintenance(
            operator, runtime, revision, expected_history=history
        ),
        restoration=SQLServerManagedStorageRestoration(
            operator, runtime, revision, expected_history=history
        ),
        probe_initialization=partial(probe_initialization_credentials, operator, runtime),
        location=f"{target.host}:{target.port}/{target.database}/{target.namespace}",
        close=partial(close_owners, connections, operator_connections),
    )
