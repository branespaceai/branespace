"""Startup Oracle composition, initialization and readiness; ordinary reads never do DDL."""

from branespace.data_layer.oracle.database.connection import OracleConnectionOwner, open_connection
from branespace.data_layer.oracle.database.migrations import require_migration_history
from branespace.data_layer.oracle.database.schema import initialize_oracle_core
from branespace.data_layer.oracle.runtime.identity import inspect_core_identity
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError


class OracleCoreStorageBootstrap:
    def __init__(self, destination):
        self._destination = destination

    def initialize(self, identity):
        try:
            return initialize_oracle_core(self._destination, identity)
        except ConversationStorageError:
            raise CoreStorageUnavailable(
                "Selected Core initialization requires recovery."
            ) from None

    def require_ready(self, identity):
        try:
            with open_connection(self._destination) as connection:
                transactions = OracleUnitOfWork(connection, readonly=True)
                with transactions.read_snapshot():
                    require_migration_history(connection, complete=True)
                    actual = inspect_core_identity(
                        connection, transactions, expected_store_id=identity.store_id
                    )
                    if actual != identity:
                        raise CoreStorageUnavailable(
                            "Oracle namespace differs from its admitted identity."
                        )
        except ConversationStorageError:
            raise CoreStorageUnavailable("Selected Core storage requires recovery.") from None


def compose_core_storage(context):
    from functools import partial

    from branespace.data_layer.oracle.agents.composition.provider import (
        OracleConversationProofProvider,
    )
    from branespace.data_layer.oracle.agents.memory.native_provisioning import (
        OracleMemoryNativeVectorLayoutProvisioner,
    )
    from branespace.data_layer.oracle.database.destination import OracleCoreDestination
    from branespace.data_layer.oracle.database.migrations import manifest_digest
    from branespace.data_layer.oracle.extensions.composition import (
        OraclePluginConfigurationProofProvider,
    )
    from branespace.data_layer.oracle.extensions.record_preparation import (
        OracleRecordSchemaMaintenance,
    )
    from branespace.data_layer.oracle.governance.identity.browser_bindings import (
        OracleLocalShellBrowserBindingStore,
    )
    from branespace.data_layer.oracle.models.native_vector_provisioning import (
        OracleNativeVectorLayoutProvisioner,
    )
    from branespace.data_layer.oracle.runtime.personal import (
        OraclePersonalCoreBackup,
        OraclePersonalCoreStorageBootstrap,
        backup_for_update,
    )
    from branespace.data_layer.oracle.runtime.privileges import probe_initialization_credentials
    from branespace.data_layer.oracle.runtime.restoration import OraclePersonalCoreRestoration
    from branespace.data_layer.oracle.substrate.statistics import OracleNativeStatsRepository
    from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
    from branespace.plugin_api.infrastructure.core_storage_v1 import (
        CoreStorageServices,
    )

    if type(context.destination) is not bytes:
        raise CoreStorageUnavailable("Oracle requires canonical destination coordinates.")
    target = OracleCoreDestination.from_bytes(context.destination)
    vault, revision = (context.credentials, context.revision)
    runtime, operator = (target.runtime(vault), target.operator(vault))
    connections = OracleConnectionOwner(
        runtime, expected_revision=revision, expected_history=context.history
    )
    bootstrap = OraclePersonalCoreStorageBootstrap(
        operator, runtime, expected_history=context.history
    )
    provider = OracleConversationProofProvider(
        runtime,
        revision.identity.store_id,
        expected_revision=revision,
        expected_history=context.history,
        connection_owner=connections,
    )
    return CoreStorageServices(
        close=connections.close,
        bootstrap=bootstrap,
        conversations=provider,
        configuration=OraclePluginConfigurationProofProvider(
            runtime,
            revision.identity.store_id,
            expected_revision=revision,
            expected_history=context.history,
            connection_owner=connections,
        ),
        statistics=OracleNativeStatsRepository(
            runtime,
            stats_reader=provider,
            expected_identity=revision.identity,
            expected_revision=revision,
            expected_history=context.history,
            connection_owner=connections,
        ),
        browser_bindings=OracleLocalShellBrowserBindingStore(
            runtime,
            revision.identity.store_id,
            expected_revision=revision,
            expected_history=context.history,
            connection_owner=connections,
        ),
        probe_initialization=partial(
            probe_initialization_credentials, operator, runtime, inspect_native_index=True
        ),
        require_revision=partial(bootstrap.require_revision, revision),
        migration_digest=manifest_digest,
        require_maintenance_target=partial(bootstrap.require_maintenance_target, revision.identity),
        maintain=bootstrap.maintain,
        inspect_maintenance=bootstrap.inspect_maintenance,
        backup=OraclePersonalCoreBackup(operator, runtime, revision),
        backup_for_update=partial(
            backup_for_update, operator, runtime, revision, expected_history=context.history
        ),
        restoration=OraclePersonalCoreRestoration(operator, runtime, revision),
        record_schemas=OracleRecordSchemaMaintenance(
            operator, runtime, revision, expected_history=context.history
        ),
        native_vector_layouts=OracleNativeVectorLayoutProvisioner(
            operator, runtime, revision, expected_history=context.history
        ),
        memory_native_vector_layouts=OracleMemoryNativeVectorLayoutProvisioner(
            operator, runtime, revision, expected_history=context.history
        ),
        location=f"{target.host}:{target.port}/{target.service_name or 'sid=' + target.sid}/{target.namespace}",
    )


def compose_managed_core_storage(context):
    from functools import partial

    from branespace.data_layer.oracle.agents.composition.provider import (
        OracleConversationProofProvider,
    )
    from branespace.data_layer.oracle.database.destination import OracleCoreDestination
    from branespace.data_layer.oracle.runtime.maintenance import OracleManagedStorageMaintenance
    from branespace.data_layer.oracle.runtime.namespace import OracleManagedNamespace
    from branespace.data_layer.oracle.runtime.privileges import probe_initialization_credentials
    from branespace.data_layer.oracle.runtime.restoration import OracleManagedStorageRestoration
    from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
    from branespace.plugin_api.infrastructure.managed_storage_v1 import (
        ManagedCoreStorageServices,
    )

    if type(context.destination) is not bytes:
        raise CoreStorageUnavailable("Oracle requires canonical destination coordinates.")
    target = OracleCoreDestination.from_bytes(context.destination)
    if target.transport != "tls":
        raise CoreStorageUnavailable("Managed database connections require verified TLS.")
    revision, history = (context.revision, context.history)
    runtime, operator = (target.runtime(context.credentials), target.operator(context.credentials))
    connections = OracleConnectionOwner(
        runtime, expected_revision=revision, expected_history=history
    )
    return ManagedCoreStorageServices(
        close=connections.close,
        bootstrap=OracleCoreStorageBootstrap(operator),
        runtime=OracleConversationProofProvider(
            runtime,
            revision.identity.store_id,
            expected_revision=revision,
            expected_history=history,
            connection_owner=connections,
        ),
        operator=OracleConversationProofProvider(
            operator,
            revision.identity.store_id,
            expected_revision=revision,
            expected_history=history,
        ),
        namespace=OracleManagedNamespace(
            operator,
            runtime,
            expected_store_id=revision.identity.store_id,
            expected_identity=revision.identity,
            expected_revision=revision,
            expected_history=history,
        ),
        maintenance=OracleManagedStorageMaintenance(
            operator, runtime, revision, expected_history=history
        ),
        restoration=OracleManagedStorageRestoration(
            operator, runtime, revision, expected_history=history
        ),
        probe_initialization=partial(probe_initialization_credentials, operator, runtime),
        location=f"{target.host}:{target.port}/{target.service_name or 'sid=' + target.sid}/{target.namespace}",
    )
