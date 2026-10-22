"""Startup MySQL composition, initialization and readiness; ordinary reads never do DDL."""

from branespace.data_layer.mysql.database.connection import open_connection
from branespace.data_layer.mysql.database.migrations import require_migration_history
from branespace.data_layer.mysql.database.schema import initialize_mysql_core
from branespace.data_layer.mysql.runtime.identity import inspect_core_identity
from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError


class MySQLCoreStorageBootstrap:
    def __init__(self, destination):
        self._destination = destination

    def initialize(self, identity):
        try:
            return initialize_mysql_core(self._destination, identity)
        except ConversationStorageError:
            raise CoreStorageUnavailable(
                "Selected Core initialization requires recovery."
            ) from None

    def require_ready(self, identity):
        try:
            with open_connection(self._destination) as connection:
                transactions = MySQLUnitOfWork(connection, readonly=True)
                with transactions.read_snapshot():
                    require_migration_history(connection, complete=True)
                    actual = inspect_core_identity(
                        connection, transactions, expected_store_id=identity.store_id
                    )
                    if actual != identity:
                        raise CoreStorageUnavailable(
                            "MySQL namespace differs from its admitted identity."
                        )
        except ConversationStorageError:
            raise CoreStorageUnavailable("Selected Core storage requires recovery.") from None


def compose_core_storage(context):
    from functools import partial

    from branespace.data_layer.mysql.agents.composition.session import (
        MySQLConversationProofProvider,
    )
    from branespace.data_layer.mysql.database.destination import MySQLCoreDestination
    from branespace.data_layer.mysql.database.migrations import manifest_digest
    from branespace.data_layer.mysql.extensions.composition import (
        MySQLPluginConfigurationProofProvider,
    )
    from branespace.data_layer.mysql.extensions.record_preparation import (
        MySQLRecordSchemaMaintenance,
    )
    from branespace.data_layer.mysql.governance.identity.browser_bindings import (
        MySQLLocalShellBrowserBindingStore,
    )
    from branespace.data_layer.mysql.runtime.personal import (
        MySQLPersonalCoreBackup,
        MySQLPersonalCoreStorageBootstrap,
        backup_for_update,
    )
    from branespace.data_layer.mysql.runtime.privileges import probe_initialization_credentials
    from branespace.data_layer.mysql.runtime.restoration import MySQLPersonalCoreRestoration
    from branespace.data_layer.mysql.substrate.statistics import MySQLNativeStatsRepository
    from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
    from branespace.plugin_api.infrastructure.core_storage_v1 import (
        CoreStorageServices,
    )

    if type(context.destination) is not bytes:
        raise CoreStorageUnavailable("MySQL requires canonical destination coordinates.")
    target = MySQLCoreDestination.from_bytes(context.destination)
    vault, revision = (context.credentials, context.revision)
    runtime, operator = (target.runtime(vault), target.operator(vault))
    bootstrap = MySQLPersonalCoreStorageBootstrap(
        operator, runtime, expected_history=context.history
    )
    provider = MySQLConversationProofProvider(
        runtime,
        revision.identity.store_id,
        expected_revision=revision,
        expected_history=context.history,
    )
    return CoreStorageServices(
        bootstrap=bootstrap,
        conversations=provider,
        configuration=MySQLPluginConfigurationProofProvider(
            runtime,
            revision.identity.store_id,
            expected_revision=revision,
            expected_history=context.history,
        ),
        statistics=MySQLNativeStatsRepository(
            runtime,
            expected_identity=revision.identity,
            expected_revision=revision,
            expected_history=context.history,
        ),
        browser_bindings=MySQLLocalShellBrowserBindingStore(
            runtime,
            revision.identity.store_id,
            expected_revision=revision,
            expected_history=context.history,
        ),
        probe_initialization=partial(probe_initialization_credentials, operator, runtime),
        require_revision=partial(bootstrap.require_revision, revision),
        migration_digest=manifest_digest,
        require_maintenance_target=partial(bootstrap.require_maintenance_target, revision.identity),
        maintain=bootstrap.maintain,
        inspect_maintenance=bootstrap.inspect_maintenance,
        backup=MySQLPersonalCoreBackup(operator, runtime, revision),
        backup_for_update=partial(
            backup_for_update, operator, runtime, revision, expected_history=context.history
        ),
        restoration=MySQLPersonalCoreRestoration(operator, runtime, revision),
        record_schemas=MySQLRecordSchemaMaintenance(
            operator, runtime, revision, expected_history=context.history
        ),
        location=f"{target.host}:{target.port}/{target.database}",
    )


def compose_managed_core_storage(context):
    from functools import partial

    from branespace.data_layer.mysql.agents.composition.session import (
        MySQLConversationProofProvider,
    )
    from branespace.data_layer.mysql.database.destination import MySQLCoreDestination
    from branespace.data_layer.mysql.runtime.maintenance import MySQLManagedStorageMaintenance
    from branespace.data_layer.mysql.runtime.namespace import MySQLManagedNamespace
    from branespace.data_layer.mysql.runtime.privileges import probe_initialization_credentials
    from branespace.data_layer.mysql.runtime.restoration import MySQLManagedStorageRestoration
    from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
    from branespace.plugin_api.infrastructure.managed_storage_v1 import (
        ManagedCoreStorageServices,
    )

    if type(context.destination) is not bytes:
        raise CoreStorageUnavailable("MySQL requires canonical destination coordinates.")
    target = MySQLCoreDestination.from_bytes(context.destination)
    if target.transport != "tls":
        raise CoreStorageUnavailable("Managed database connections require verified TLS.")
    revision, history = (context.revision, context.history)
    runtime, operator = (target.runtime(context.credentials), target.operator(context.credentials))
    return ManagedCoreStorageServices(
        bootstrap=MySQLCoreStorageBootstrap(operator),
        runtime=MySQLConversationProofProvider(
            runtime,
            revision.identity.store_id,
            expected_revision=revision,
            expected_history=history,
        ),
        operator=MySQLConversationProofProvider(
            operator,
            revision.identity.store_id,
            expected_revision=revision,
            expected_history=history,
        ),
        namespace=MySQLManagedNamespace(
            operator,
            runtime,
            expected_store_id=revision.identity.store_id,
            expected_identity=revision.identity,
            expected_revision=revision,
            expected_history=history,
        ),
        maintenance=MySQLManagedStorageMaintenance(
            operator, runtime, revision, expected_history=history
        ),
        restoration=MySQLManagedStorageRestoration(
            operator, runtime, revision, expected_history=history
        ),
        probe_initialization=partial(probe_initialization_credentials, operator, runtime),
        location=f"{target.host}:{target.port}/{target.database}",
    )
