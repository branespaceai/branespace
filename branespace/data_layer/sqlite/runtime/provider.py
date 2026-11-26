"""SQLite implementation of the startup storage factory contract."""

from functools import partial
from pathlib import Path

from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.extensions.configuration.composition import (
    SQLitePluginConfigurationProvider,
)
from branespace.data_layer.sqlite.extensions.domain_records.preparation import (
    SQLiteRecordSchemaMaintenance,
)
from branespace.data_layer.sqlite.governance.local_shell_browser_bindings import (
    SQLiteLocalShellBrowserBindingStore,
)
from branespace.data_layer.sqlite.runtime.initialization import SQLiteCoreStorageBootstrap
from branespace.data_layer.sqlite.runtime.personal_backup import (
    SQLitePersonalCoreBackup,
    backup_for_update,
)
from branespace.data_layer.sqlite.runtime.personal_restore import SQLitePersonalCoreRestoration
from branespace.data_layer.sqlite.runtime.provider_selection import (
    inspect_personal_maintenance,
    maintain_personal_selection,
    migration_manifest_digest,
    require_current_selection,
    require_personal_maintenance_target,
)
from branespace.data_layer.sqlite.substrate.statistics.repository import SQLiteNativeStatsRepository
from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.plugin_api.infrastructure.core_storage_v1 import (
    CoreStorageContext,
    CoreStorageServices,
)


def compose_core_storage(context: CoreStorageContext) -> CoreStorageServices:
    path, revision = context.destination, context.revision
    if not isinstance(path, Path) or not path.is_absolute():
        raise CoreStorageUnavailable("SQLite requires an explicit absolute database path.")
    owner = SQLiteConnectionOwner(
        path,
        expected_identity=revision.identity,
        expected_revision=revision,
        expected_history=context.history,
    )
    arguments = dict(
        expected_identity=revision.identity,
        expected_revision=revision,
        expected_history=context.history,
        connection_owner=owner,
    )
    provider = SQLiteConversationStorageProvider(path, **arguments)
    return CoreStorageServices(
        close=owner.close,
        bootstrap=SQLiteCoreStorageBootstrap(path),
        conversations=provider,
        configuration=SQLitePluginConfigurationProvider(path, **arguments),
        statistics=SQLiteNativeStatsRepository(path, stats_reader=provider, **arguments),
        browser_bindings=SQLiteLocalShellBrowserBindingStore(path, **arguments),
        probe_initialization=lambda: None,
        require_revision=partial(
            require_current_selection,
            path,
            revision,
            expected_history=context.history,
            connection_owner=owner,
        ),
        migration_digest=migration_manifest_digest,
        require_maintenance_target=partial(
            require_personal_maintenance_target,
            path,
            revision.identity,
            expected_history=context.history,
        ),
        maintain=lambda before, after, digest: maintain_personal_selection(
            path,
            before=before,
            after=after,
            migration_digest=digest,
            expected_history=context.history,
        ),
        inspect_maintenance=partial(
            inspect_personal_maintenance, path, expected_history=context.history
        ),
        location=str(path),
        backup=SQLitePersonalCoreBackup(path, revision),
        restoration=SQLitePersonalCoreRestoration(path, revision),
        backup_for_update=partial(
            backup_for_update, path, revision, expected_history=context.history
        ),
        record_schemas=SQLiteRecordSchemaMaintenance(
            path, revision, expected_history=context.history
        ),
    )
