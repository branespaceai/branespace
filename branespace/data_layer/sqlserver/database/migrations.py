"""Checksummed SQLServer DDL with retained started receipts, never blind replay."""

import json
from dataclasses import asdict, dataclass
from hashlib import sha256

from branespace.data_layer.native_files import resources
from branespace.data_layer.sqlserver.database.connection import (
    _LEGACY_SUBSTRATE_TABLES,
    _MEMORY_CORPUS_TABLES,
    _MESSAGE_VECTOR_TABLES,
    _RECORD_PREPARATION_TABLES,
    _STRUCTURED_CONTENT_TABLES,
)
from branespace.data_layer.sqlserver.database.statements import execute, rows
from branespace.data_layer.sqlserver.transactions.unit_of_work import in_transaction
from branespace.kernel.domain.substrate.storage import (
    CoreStorageUnavailable,
    storage_payload_digest,
)
from branespace.plugin_api.infrastructure.maintenance_v1 import CoreStorageMigration

_SOURCES = (
    "substrate/json",
    "substrate/substrate",
    "governance/commands",
    "governance/identity",
    "governance/connections",
    "governance/permissions",
    "agents/runtime",
    "substrate/configuration",
    "agents/conversations",
    "agents/profiles",
    "governance/nodes",
    "agents/inputs",
    "agents/intake",
    "agents/deletions",
    "substrate/operational",
    "substrate/notifications",
    "tools/authorizations",
    "tools/operations",
    "computer/operations",
    "agents/delegations",
    "agents/challenges",
    "computer/approvals",
    "relevance/queries",
    "relevance/messages",
    "relevance/feedback",
    "extensions/domain_records",
    "substrate/memory",
    "relevance/projections",
    "extensions/registry_sources",
    "governance/browser_bindings",
    "substrate/statistics",
    "substrate/management",
    "substrate/changes",
    "guards/agents/agent_run_sequential_delegations/after_insert",
    "guards/agents/agent_run_sequential_delegations/before_delete",
    "guards/agents/agent_run_sequential_delegations/before_insert",
    "guards/agents/agent_run_sequential_delegations/before_update",
    "guards/agents/agent_run_sequential_supervised_challenges/before_insert",
    "guards/agents/agent_run_sequential_supervised_challenges/before_update",
    "guards/agents/computer_supervised_challenges/before_insert",
    "guards/agents/computer_supervised_challenges/before_update",
    "guards/agents/conversation_agent_turns/before_insert",
    "guards/agents/conversation_agent_turns/before_update",
    "guards/agents/conversation_input_controls/before_insert",
    "guards/agents/conversation_input_controls/before_update",
    "guards/agents/moves/after_insert",
    "guards/agents/moves/after_update",
    "guards/agents/moves/before_delete",
    "guards/agents/moves/before_insert",
    "guards/agents/moves/before_update",
    "guards/computer/agent_run_sequential_computer_operation_approvals/before_insert",
    "guards/computer/agent_run_sequential_computer_operation_approvals/before_update",
    "guards/extensions/plugin_domain_record_corpus_events/before_delete",
    "guards/extensions/plugin_domain_record_corpus_events/before_insert",
    "guards/extensions/plugin_domain_record_corpus_events/before_update",
    "guards/extensions/plugin_domain_record_current/before_insert",
    "guards/extensions/plugin_domain_record_current/before_update",
    "guards/governance/core_history_deletion_exclusions/before_delete",
    "guards/governance/core_history_deletion_exclusions/before_update",
    "guards/governance/core_storage_history_receipts/before_delete",
    "guards/governance/core_storage_history_receipts/before_update",
    "guards/governance/core_storage_identity/before_delete",
    "guards/governance/core_storage_identity/before_update",
    "guards/governance/local_shell_browser_bindings/before_update",
    "guards/relevance/conversation_relevance_messages/after_insert",
    "guards/relevance/conversation_relevance_messages/after_update",
    "guards/relevance/events/after_insert",
    "guards/relevance/relevance_host_projection_abandonments/before_delete",
    "guards/relevance/relevance_host_projection_abandonments/before_insert",
    "guards/relevance/relevance_host_projection_abandonments/before_update",
    "guards/relevance/relevance_host_projection_coordination/after_insert",
    "guards/relevance/relevance_host_projection_coordination/after_update",
    "guards/relevance/relevance_host_projection_coordination/before_delete",
    "guards/relevance/relevance_host_projection_coordination/before_insert",
    "guards/relevance/relevance_host_projection_coordination/before_update",
    "guards/substrate/events/before_delete",
    "guards/substrate/events/before_insert",
    "guards/substrate/events/before_update",
    "guards/substrate/jobs/before_insert",
    "guards/substrate/jobs/before_update",
    "guards/substrate/managed_migration_steps/before_delete",
    "guards/substrate/managed_migration_steps/before_update",
    "guards/substrate/managed_namespace_history/before_delete",
    "guards/substrate/managed_namespace_history/before_update",
    "guards/substrate/memory_revectorization_job_authorizations/before_delete",
    "guards/substrate/memory_revectorization_job_authorizations/before_insert",
    "guards/substrate/memory_revectorization_job_authorizations/before_update",
    "guards/substrate/native_stat_observations/before_insert",
    "guards/substrate/native_stat_observations/before_update",
    "guards/substrate/native_stat_values/before_insert",
    "guards/substrate/native_stat_values/before_update",
    "guards/substrate/relation_participants/before_insert",
    "guards/substrate/relation_participants/before_update",
    "guards/substrate/settings/before_delete",
    "guards/substrate/settings/before_insert",
    "guards/substrate/settings/before_update",
    "guards/tools/agent_tool_operation_approvals/before_insert",
    "guards/tools/agent_tool_operation_approvals/before_update",
)

# Trigger execution defaults XACT_ABORT to ON even when the calling session
# uses OFF. Each native guard sets OFF explicitly: a rejection must remain
# recoverable through the owning store's savepoint or outer transaction.


@dataclass(frozen=True, slots=True)
class SQLServerMigration:
    version: str
    name: str
    source: str

    @property
    def checksum(self):
        return sha256(self.source.encode()).hexdigest()


def load_migrations() -> tuple[SQLServerMigration, ...]:
    root = resources.files("branespace.data_layer.sqlserver.migrations")

    def inventory(node, prefix=""):
        result = set()
        for item in node.iterdir():
            if item.is_dir() and item.name != "__pycache__":
                result |= inventory(item, prefix + item.name + "/")
            elif item.is_file() and item.name.endswith(".sql"):
                result.add(prefix + item.name)
        return result

    actual = inventory(root)
    if actual != {name + ".sql" for name in _SOURCES} | {
        "substrate/structured_content.sql",
        "relevance/message_vectors.sql",
        "substrate/memory_corpus.sql",
        "extensions/record_fields.sql",
    }:
        raise CoreStorageUnavailable("SQLServer migration resource inventory differs.")
    result = []
    for group, name in enumerate(_SOURCES, 1):
        source = root.joinpath(name + ".sql").read_text(encoding="utf-8")
        if not source or len(source.encode()) > 1024 * 1024:
            raise CoreStorageUnavailable("SQLServer migration resource is invalid.")
        for index, statement in enumerate(
            (s.strip() for s in source.split("\n/\n") if s.strip()), 1
        ):
            result.append(SQLServerMigration(f"{group:04d}.{index:04d}", name, statement))
    from branespace.data_layer.sqlserver.database.change_tracking import change_tracking_statements

    for index, statement in enumerate(
        change_tracking_statements(tables=_LEGACY_SUBSTRATE_TABLES), 1
    ):
        result.append(
            SQLServerMigration(f"{len(_SOURCES) + 1:04d}.{index:04d}", "mutation-clock", statement)
        )
    # Append after the immutable legacy mutation-clock cohort. Adding tables
    # must not renumber or rehash already-applied native DDL receipts.
    source = root.joinpath("substrate/structured_content.sql").read_text(encoding="utf-8")
    if not source or len(source.encode("utf-8")) > 1024 * 1024:
        raise CoreStorageUnavailable("SQLServer content migration resource is invalid.")
    statements = tuple(value.strip() for value in source.split("\n/\n") if value.strip())
    guards = change_tracking_statements(tables=_STRUCTURED_CONTENT_TABLES)
    for index, statement in enumerate((*statements, *guards), 1):
        result.append(
            SQLServerMigration(
                f"{len(_SOURCES) + 2:04d}.{index:04d}", "substrate/structured_content", statement
            )
        )
    source = root.joinpath("relevance/message_vectors.sql").read_text(encoding="utf-8")
    if not source or len(source.encode("utf-8")) > 1024 * 1024:
        raise CoreStorageUnavailable("Message vector migration resource is invalid.")
    statements = tuple(value.strip() for value in source.split("\n/\n") if value.strip())
    for index, statement in enumerate(
        (*statements, *change_tracking_statements(tables=_MESSAGE_VECTOR_TABLES)), 1
    ):
        result.append(
            SQLServerMigration(
                f"{len(_SOURCES) + 3:04d}.{index:04d}", "relevance/message_vectors", statement
            )
        )
    source = root.joinpath("substrate/memory_corpus.sql").read_text(encoding="utf-8")
    if not source or len(source.encode("utf-8")) > 1024 * 1024:
        raise CoreStorageUnavailable("Memory corpus migration resource is invalid.")
    statements = tuple(value.strip() for value in source.split("\n/\n") if value.strip())
    for index, statement in enumerate(
        (*statements, *change_tracking_statements(tables=_MEMORY_CORPUS_TABLES)), 1
    ):
        result.append(
            SQLServerMigration(
                f"{len(_SOURCES) + 4:04d}.{index:04d}", "substrate/memory_corpus", statement
            )
        )
    source = root.joinpath("extensions/record_fields.sql").read_text(encoding="utf-8")
    if not source or len(source.encode("utf-8")) > 1024 * 1024:
        raise CoreStorageUnavailable("Record preparation migration resource is invalid.")
    statements = tuple(value.strip() for value in source.split("\n/\n") if value.strip())
    for index, statement in enumerate(
        (*statements, *change_tracking_statements(tables=_RECORD_PREPARATION_TABLES)), 1
    ):
        result.append(
            SQLServerMigration(
                f"{len(_SOURCES) + 5:04d}.{index:04d}",
                "extensions/record_fields",
                statement,
            )
        )
    return tuple(result)


def manifest_digest(migrations=None):
    selected = load_migrations() if migrations is None else migrations
    return sha256(
        json.dumps(
            [(m.version, m.name, m.checksum) for m in selected], separators=(",", ":")
        ).encode()
    ).hexdigest()


def require_migration_history(connection, *, complete, migrations=None):
    selected = load_migrations() if migrations is None else migrations
    records = rows(
        connection,
        "SELECT version,name,checksum,outcome FROM core_schema_migrations ORDER BY version",
    )
    if len(records) > len(selected) or (complete and len(records) != len(selected)):
        raise CoreStorageUnavailable("SQLServer schema requires explicit maintenance.")
    for record, item in zip(records, selected, strict=False):
        if record != {
            "version": item.version,
            "name": item.name,
            "checksum": item.checksum,
            "outcome": "applied",
        }:
            raise CoreStorageUnavailable(
                "SQLServer DDL history differs or requires explicit repair."
            )
    return selected[len(records) :]


def _require_operator_scope(connection, require_custody):
    if in_transaction(connection) or not connection.autocommit:
        raise CoreStorageUnavailable("SQLServer DDL cannot run inside an application transaction.")
    require_custody()


def run_forward_migrations(connection, *, require_custody, migrations=None):
    _require_operator_scope(connection, require_custody)
    migrations = load_migrations() if migrations is None else migrations
    pending = require_migration_history(connection, complete=False, migrations=migrations)
    for item in pending:
        _require_operator_scope(connection, require_custody)
        execute(
            connection,
            (
                "INSERT INTO core_schema_migrations (version,name,checksum,outcome) VALUES "
                "(%(version)s,%(name)s,%(checksum)s,'started')"
            ),
            {"version": item.version, "name": item.name, "checksum": item.checksum},
        )
        # Retain started custody before dispatch. A missing acknowledgement
        # requires explicit native readback; it never authorizes blind DDL replay.
        execute(
            connection,
            item.source.replace("[__core__]", "[" + connection.destination.namespace + "]"),
        )
        require_valid_objects(connection)
        _require_operator_scope(connection, require_custody)
        if (
            execute(
                connection,
                (
                    "UPDATE core_schema_migrations SET outcome='applied' WHERE "
                    "version=%(version)s AND checksum=%(checksum)s AND outcome='started'"
                ),
                {"version": item.version, "checksum": item.checksum},
            )
            != 1
        ):
            raise CoreStorageUnavailable("SQLServer DDL receipt is unavailable.")
    require_migration_history(connection, complete=True, migrations=migrations)
    return len(pending)


def confirm_migration_repair(connection, version, checksum, verify, *, require_custody):
    """Explicit exact native readback; the failed/uncertain statement is not retried."""
    _require_operator_scope(connection, require_custody)
    migrations = load_migrations()
    records = rows(
        connection,
        "SELECT version,name,checksum,outcome FROM core_schema_migrations ORDER BY version",
    )
    if not records or len(records) > len(migrations):
        raise CoreStorageUnavailable("SQLServer repair has no exact pending migration.")
    for index, record in enumerate(records):
        item = migrations[index]
        expected = {
            "version": item.version,
            "name": item.name,
            "checksum": item.checksum,
            "outcome": "started" if index == len(records) - 1 else "applied",
        }
        if record != expected:
            raise CoreStorageUnavailable("SQLServer repair migration prefix differs.")
    pending = migrations[len(records) - 1]
    if (version, checksum) != (pending.version, pending.checksum) or verify() is not True:
        raise CoreStorageUnavailable("SQLServer migration repair has not been proved.")
    _require_operator_scope(connection, require_custody)
    if (
        execute(
            connection,
            (
                "UPDATE core_schema_migrations SET outcome='applied' WHERE version=%(version)s "
                "AND checksum=%(checksum)s AND outcome='started'"
            ),
            {"version": version, "checksum": checksum},
        )
        != 1
    ):
        raise CoreStorageUnavailable("SQLServer repair receipt changed before publication.")


def require_valid_objects(connection):
    invalid = rows(
        connection,
        "SELECT name FROM sys.check_constraints WHERE schema_id=SCHEMA_ID() AND (is_disabled=1 OR is_not_trusted=1) "
        "UNION ALL SELECT name FROM sys.foreign_keys WHERE schema_id=SCHEMA_ID() AN"
        "D (is_disabled=1 OR is_not_trusted=1) "
        "UNION ALL SELECT t.name FROM sys.triggers t JOIN sys.objects o ON o.object"
        "_id=t.object_id WHERE o.schema_id=SCHEMA_ID() AND t.is_disabled=1",
    )
    if invalid:
        raise CoreStorageUnavailable("SQL Server schema enforcement is unavailable.")


@dataclass(frozen=True, slots=True)
class SQLServerRecoverySource:
    migration_digest: str
    catalog_digest: str
    tables: tuple[str, ...]
    transformations: tuple[CoreStorageMigration, ...]

    @property
    def catalog_profile(self):
        return dict(
            schema_version=1,
            sqlserver_major=17,
            migration_digest=self.migration_digest,
            catalog_digest=self.catalog_digest,
            tables=list(self.tables),
        )


# Exact release-owned declarations; a migration prefix alone cannot authorize recovery.
APPROVED_RECOVERY_SOURCES: tuple[SQLServerRecoverySource, ...] = ()


@dataclass(frozen=True, slots=True)
class SQLServerRecoveryCatalog:
    declaration: SQLServerRecoverySource
    source: tuple[SQLServerMigration, ...]
    target: tuple[SQLServerMigration, ...]

    @property
    def source_digest(self):
        return manifest_digest(self.source)

    @property
    def target_digest(self):
        return manifest_digest(self.target)

    @property
    def transformation_digest(self):
        return storage_payload_digest([asdict(item) for item in self.declaration.transformations])


def forward_recovery_catalog(source_digest):
    sources = [item for item in APPROVED_RECOVERY_SOURCES if item.migration_digest == source_digest]
    if len(sources) != 1 or not sources[0].transformations:
        raise CoreStorageUnavailable(
            "SQL Server backup has no declared forward schema recovery route."
        )
    source, target = sources[0], load_migrations()
    count = len(target) - len(source.transformations)
    if (
        count < 1
        or manifest_digest(target[:count]) != source_digest
        or tuple(
            CoreStorageMigration(item.version, item.name, item.checksum) for item in target[count:]
        )
        != source.transformations
    ):
        raise CoreStorageUnavailable(
            "SQL Server recovery declarations differ from trusted migrations."
        )
    return SQLServerRecoveryCatalog(source, target[:count], target)
