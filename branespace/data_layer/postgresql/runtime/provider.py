"""PostgreSQL implementation of the startup storage factory contract."""

from functools import partial

from branespace.data_layer.postgresql.agents.composition.provider import (
    PostgreSQLConversationProofProvider,
)
from branespace.data_layer.postgresql.agents.memory.native_provisioning import (
    PostgreSQLMemoryNativeVectorLayoutProvisioner,
)
from branespace.data_layer.postgresql.database.connection import PostgreSQLConnectionOwner
from branespace.data_layer.postgresql.database.destination import PostgreSQLCoreDestination
from branespace.data_layer.postgresql.database.migrations import manifest_digest
from branespace.data_layer.postgresql.database.probe import probe_initialization_credentials
from branespace.data_layer.postgresql.extensions.composition import (
    PostgreSQLPluginConfigurationProofProvider,
)
from branespace.data_layer.postgresql.extensions.record_preparation import (
    PostgreSQLRecordSchemaMaintenance,
)
from branespace.data_layer.postgresql.governance.identity.browser_bindings import (
    PostgreSQLLocalShellBrowserBindingStore,
)
from branespace.data_layer.postgresql.models.native_vector_provisioning import (
    PostgreSQLNativeVectorLayoutProvisioner,
)
from branespace.data_layer.postgresql.runtime.initialization import PostgreSQLCoreStorageBootstrap
from branespace.data_layer.postgresql.runtime.maintenance import PostgreSQLManagedStorageMaintenance
from branespace.data_layer.postgresql.runtime.namespace import PostgreSQLManagedNamespace
from branespace.data_layer.postgresql.runtime.personal import (
    PostgreSQLPersonalCoreBackup,
    PostgreSQLPersonalCoreStorageBootstrap,
    backup_for_update,
)
from branespace.data_layer.postgresql.runtime.restoration import (
    PostgreSQLManagedStorageRestoration,
    PostgreSQLPersonalCoreRestoration,
)
from branespace.data_layer.postgresql.substrate.statistics import PostgreSQLNativeStatsRepository
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.plugin_api.infrastructure.core_storage_v1 import (
    CoreStorageContext,
    CoreStorageServices,
)
from branespace.plugin_api.infrastructure.managed_storage_v1 import (
    ManagedCoreStorageContext,
    ManagedCoreStorageServices,
)


def compose_core_storage(context: CoreStorageContext) -> CoreStorageServices:
    if type(context.destination) is not bytes:
        raise CoreStorageUnavailable("PostgreSQL requires canonical destination coordinates.")
    target = PostgreSQLCoreDestination.from_bytes(context.destination)
    vault, revision = context.credentials, context.revision
    runtime, operator = target.runtime(vault), target.operator(vault)
    connections = PostgreSQLConnectionOwner(
        runtime, expected_revision=revision, expected_history=context.history
    )
    bootstrap = PostgreSQLPersonalCoreStorageBootstrap(
        operator, runtime, expected_history=context.history
    )
    provider = PostgreSQLConversationProofProvider(
        runtime,
        revision.identity.store_id,
        expected_revision=revision,
        expected_history=context.history,
        connection_owner=connections,
    )
    return CoreStorageServices(
        bootstrap=bootstrap,
        conversations=provider,
        configuration=PostgreSQLPluginConfigurationProofProvider(
            runtime,
            revision.identity.store_id,
            expected_revision=revision,
            expected_history=context.history,
            connection_owner=connections,
        ),
        statistics=PostgreSQLNativeStatsRepository(
            runtime,
            stats_reader=provider,
            expected_identity=revision.identity,
            expected_revision=revision,
            expected_history=context.history,
            connection_owner=connections,
        ),
        browser_bindings=PostgreSQLLocalShellBrowserBindingStore(
            runtime,
            revision.identity.store_id,
            expected_revision=revision,
            expected_history=context.history,
            connection_owner=connections,
        ),
        probe_initialization=partial(probe_initialization_credentials, operator, runtime),
        require_revision=partial(bootstrap.require_revision, revision),
        migration_digest=manifest_digest,
        require_maintenance_target=partial(bootstrap.require_maintenance_target, revision.identity),
        maintain=bootstrap.maintain,
        inspect_maintenance=bootstrap.inspect_maintenance,
        backup=PostgreSQLPersonalCoreBackup(operator, runtime, revision),
        backup_for_update=partial(
            backup_for_update, operator, runtime, revision, expected_history=context.history
        ),
        restoration=PostgreSQLPersonalCoreRestoration(operator, runtime, revision),
        record_schemas=PostgreSQLRecordSchemaMaintenance(
            operator, runtime, revision, expected_history=context.history
        ),
        native_vector_layouts=PostgreSQLNativeVectorLayoutProvisioner(
            operator, runtime, revision, expected_history=context.history
        ),
        memory_native_vector_layouts=PostgreSQLMemoryNativeVectorLayoutProvisioner(
            operator, runtime, revision, expected_history=context.history
        ),
        location=f"{target.host}:{target.port}/{target.database}/{target.namespace}",
        close=connections.close,
    )


def compose_managed_core_storage(context: ManagedCoreStorageContext) -> ManagedCoreStorageServices:
    if type(context.destination) is not bytes:
        raise CoreStorageUnavailable("PostgreSQL requires canonical destination coordinates.")
    target = PostgreSQLCoreDestination.from_bytes(context.destination)
    if target.transport != "tls":
        raise CoreStorageUnavailable("Managed database connections require verified TLS.")
    revision, history = context.revision, context.history
    runtime, operator = target.runtime(context.credentials), target.operator(context.credentials)
    connections = PostgreSQLConnectionOwner(
        runtime, expected_revision=revision, expected_history=history
    )
    return ManagedCoreStorageServices(
        bootstrap=PostgreSQLCoreStorageBootstrap(operator),
        runtime=PostgreSQLConversationProofProvider(
            runtime,
            revision.identity.store_id,
            expected_revision=revision,
            expected_history=history,
            connection_owner=connections,
        ),
        operator=PostgreSQLConversationProofProvider(
            operator,
            revision.identity.store_id,
            expected_revision=revision,
            expected_history=history,
        ),
        namespace=PostgreSQLManagedNamespace(
            operator,
            runtime,
            expected_store_id=revision.identity.store_id,
            expected_identity=revision.identity,
            expected_revision=revision,
            expected_history=history,
        ),
        maintenance=PostgreSQLManagedStorageMaintenance(
            operator, runtime, revision, expected_history=history
        ),
        restoration=PostgreSQLManagedStorageRestoration(
            operator, runtime, revision, expected_history=history
        ),
        probe_initialization=partial(probe_initialization_credentials, operator, runtime),
        location=f"{target.host}:{target.port}/{target.database}/{target.namespace}",
        close=connections.close,
    )
