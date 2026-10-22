"""Checksummed MySQL DDL with retained started receipts, never blind replay."""

import json
from dataclasses import asdict, dataclass
from hashlib import sha256

from branespace.data_layer.mysql.database.connection import (
    _LEGACY_SUBSTRATE_TABLES,
    _MEMORY_CORPUS_TABLES,
    _MESSAGE_VECTOR_TABLES,
    _RECORD_FIELD_TABLES,
    _STRUCTURED_CONTENT_TABLES,
)
from branespace.data_layer.mysql.database.statements import execute, rows
from branespace.data_layer.mysql.transactions.unit_of_work import in_transaction
from branespace.data_layer.native_files import resources
from branespace.kernel.domain.substrate.storage import (
    CoreStorageUnavailable,
    storage_payload_digest,
)
from branespace.plugin_api.infrastructure.maintenance_v1 import CoreStorageMigration

_SOURCES = (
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
    "agents/challenge_admission",
    "computer/approvals",
    "relevance/queries",
    "relevance/messages",
    "relevance/feedback",
    "extensions/domain_records",
    "substrate/memory",
    "relevance/projections",
    "relevance/projection_guards",
    "relevance/projection_sources",
    "extensions/registry_sources",
    "governance/browser_bindings",
    "substrate/statistics",
    "substrate/management",
    "substrate/changes",
    "substrate/writer",
)


@dataclass(frozen=True, slots=True)
class MySQLMigration:
    version: str
    name: str
    source: str

    @property
    def checksum(self):
        return sha256(self.source.encode()).hexdigest()


def load_migrations() -> tuple[MySQLMigration, ...]:
    root = resources.files("branespace.data_layer.mysql.migrations")
    actual = {
        group.name + "/" + item.name
        for group in root.iterdir()
        if group.is_dir() and group.name != "__pycache__"
        for item in group.iterdir()
        if item.is_file() and item.name.endswith(".sql")
    }
    if actual != {name + ".sql" for name in _SOURCES} | {
        "substrate/structured_content.sql",
        "relevance/message_vectors.sql",
        "substrate/memory_corpus.sql",
        "extensions/record_fields.sql",
    }:
        raise CoreStorageUnavailable("MySQL migration resource inventory differs.")
    result = []
    for group, name in enumerate(_SOURCES, 1):
        source = root.joinpath(name + ".sql").read_text(encoding="utf-8")
        if not source or len(source.encode()) > 1024 * 1024:
            raise CoreStorageUnavailable("MySQL migration resource is invalid.")
        for index, statement in enumerate(
            (s.strip() for s in source.split("\n/\n") if s.strip()), 1
        ):
            result.append(MySQLMigration(f"{group:04d}.{index:04d}", name, statement))
    from branespace.data_layer.mysql.database.change_tracking import change_tracking_statements

    for index, statement in enumerate(
        change_tracking_statements(tables=_LEGACY_SUBSTRATE_TABLES), 1
    ):
        result.append(
            MySQLMigration(f"{len(_SOURCES) + 1:04d}.{index:04d}", "mutation-clock", statement)
        )
    # Append after the immutable legacy mutation-clock cohort. Adding tables
    # must not renumber or rehash already-applied native DDL receipts.
    source = root.joinpath("substrate/structured_content.sql").read_text(encoding="utf-8")
    if not source or len(source.encode("utf-8")) > 1024 * 1024:
        raise CoreStorageUnavailable("MySQL content migration resource is invalid.")
    statements = tuple(value.strip() for value in source.split("\n/\n") if value.strip())
    guards = change_tracking_statements(tables=_STRUCTURED_CONTENT_TABLES, include_inventory=False)
    for index, statement in enumerate((*statements, *guards), 1):
        result.append(
            MySQLMigration(
                f"{len(_SOURCES) + 2:04d}.{index:04d}", "substrate/structured_content", statement
            )
        )
    source = root.joinpath("relevance/message_vectors.sql").read_text(encoding="utf-8")
    if not source or len(source.encode("utf-8")) > 1024 * 1024:
        raise CoreStorageUnavailable("Message vector migration resource is invalid.")
    statements = tuple(value.strip() for value in source.split("\n/\n") if value.strip())
    for index, statement in enumerate(
        (
            *statements,
            *change_tracking_statements(tables=_MESSAGE_VECTOR_TABLES, include_inventory=False),
        ),
        1,
    ):
        result.append(
            MySQLMigration(
                f"{len(_SOURCES) + 3:04d}.{index:04d}", "relevance/message_vectors", statement
            )
        )
    source = root.joinpath("substrate/memory_corpus.sql").read_text(encoding="utf-8")
    if not source or len(source.encode("utf-8")) > 1024 * 1024:
        raise CoreStorageUnavailable("Memory corpus migration resource is invalid.")
    statements = tuple(value.strip() for value in source.split("\n/\n") if value.strip())
    for index, statement in enumerate(
        (
            *statements,
            *change_tracking_statements(tables=_MEMORY_CORPUS_TABLES, include_inventory=False),
        ),
        1,
    ):
        result.append(
            MySQLMigration(
                f"{len(_SOURCES) + 4:04d}.{index:04d}", "substrate/memory_corpus", statement
            )
        )
    source = root.joinpath("extensions/record_fields.sql").read_text(encoding="utf-8")
    if not source or len(source.encode("utf-8")) > 1024 * 1024:
        raise CoreStorageUnavailable("Record field migration resource is invalid.")
    statements = tuple(value.strip() for value in source.split("\n/\n") if value.strip())
    for index, statement in enumerate(
        (
            *statements,
            *change_tracking_statements(tables=_RECORD_FIELD_TABLES, include_inventory=False),
        ),
        1,
    ):
        result.append(
            MySQLMigration(
                f"{len(_SOURCES) + 5:04d}.{index:04d}", "extensions/record_fields", statement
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
        raise CoreStorageUnavailable("MySQL schema requires explicit maintenance.")
    for record, item in zip(records, selected, strict=False):
        if record != {
            "version": item.version,
            "name": item.name,
            "checksum": item.checksum,
            "outcome": "applied",
        }:
            raise CoreStorageUnavailable("MySQL DDL history differs or requires explicit repair.")
    return selected[len(records) :]


def _require_operator_scope(connection, require_custody):
    if in_transaction(connection) or not connection.get_autocommit():
        raise CoreStorageUnavailable("MySQL DDL cannot run inside an application transaction.")
    require_custody()


def run_forward_migrations(connection, *, require_custody, migrations=None):
    _require_operator_scope(connection, require_custody)
    pending = require_migration_history(connection, complete=False, migrations=migrations)
    for item in pending:
        _require_operator_scope(connection, require_custody)
        execute(
            connection,
            "INSERT INTO core_schema_migrations (version,name,checksum,outcome) VALUES (%s,%s,%s,'started')",
            (item.version, item.name, item.checksum),
        )
        # The started marker commits before dispatch. MySQL's atomic DDL does
        # not make the marker, DDL and acknowledgement one transaction.
        execute(connection, item.source)
        require_valid_objects(connection)
        _require_operator_scope(connection, require_custody)
        if (
            execute(
                connection,
                (
                    "UPDATE core_schema_migrations SET outcome='applied' WHERE version=%s AND "
                    "checksum=%s AND outcome='started'"
                ),
                (item.version, item.checksum),
            )
            != 1
        ):
            raise CoreStorageUnavailable("MySQL DDL receipt is unavailable.")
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
        raise CoreStorageUnavailable("MySQL repair has no exact pending migration.")
    for index, record in enumerate(records):
        item = migrations[index]
        expected = {
            "version": item.version,
            "name": item.name,
            "checksum": item.checksum,
            "outcome": "started" if index == len(records) - 1 else "applied",
        }
        if record != expected:
            raise CoreStorageUnavailable("MySQL repair migration prefix differs.")
    pending = migrations[len(records) - 1]
    if (version, checksum) != (pending.version, pending.checksum) or verify() is not True:
        raise CoreStorageUnavailable("MySQL migration repair has not been proved.")
    _require_operator_scope(connection, require_custody)
    if (
        execute(
            connection,
            (
                "UPDATE core_schema_migrations SET outcome='applied' WHERE version=%s AND "
                "checksum=%s AND outcome='started'"
            ),
            (version, checksum),
        )
        != 1
    ):
        raise CoreStorageUnavailable("MySQL repair receipt changed before publication.")


def require_valid_objects(connection):
    invalid = rows(
        connection,
        (
            "SELECT CONSTRAINT_NAME FROM information_schema.TABLE_CONSTRAINTS WHERE "
            "TABLE_SCHEMA=DATABASE() AND CONSTRAINT_TYPE='CHECK' AND ENFORCED<>'YES' LIMIT 1"
        ),
    )
    if invalid:
        raise CoreStorageUnavailable("MySQL schema constraint enforcement is unavailable.")


@dataclass(frozen=True, slots=True)
class MySQLRecoverySource:
    migration_digest: str
    catalog_digest: str
    tables: tuple[str, ...]
    transformations: tuple[CoreStorageMigration, ...]

    @property
    def catalog_profile(self):
        return dict(
            schema_version=1,
            mysql_series="8.4",
            migration_digest=self.migration_digest,
            catalog_digest=self.catalog_digest,
            tables=list(self.tables),
        )


# Exact release-owned declarations; a prefix alone never authorizes recovery.
APPROVED_RECOVERY_SOURCES: tuple[MySQLRecoverySource, ...] = ()


@dataclass(frozen=True, slots=True)
class MySQLRecoveryCatalog:
    declaration: MySQLRecoverySource
    source: tuple[MySQLMigration, ...]
    target: tuple[MySQLMigration, ...]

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
        raise CoreStorageUnavailable("MySQL backup has no declared forward schema recovery route.")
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
        raise CoreStorageUnavailable("MySQL recovery declarations differ from trusted migrations.")
    return MySQLRecoveryCatalog(source, target[:count], target)
