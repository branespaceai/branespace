"""Exact Oracle migration resources and durable, nontransactional DDL receipts.

Oracle DDL commits implicitly. A started receipt therefore requires explicit
operator reconciliation; it is never treated as a rolled-back statement.
"""

import json
import time
from dataclasses import asdict, dataclass
from hashlib import sha256

from oracledb import DatabaseError

from branespace.data_layer.native_files import resources
from branespace.data_layer.oracle.database.connection import (
    _LEGACY_SUBSTRATE_TABLES,
    _MEMORY_CORPUS_TABLES,
    _MESSAGE_VECTOR_TABLES,
    _RECORD_FIELD_TABLES,
    _STRUCTURED_CONTENT_TABLES,
)
from branespace.data_layer.oracle.database.statements import execute, rows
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
)


@dataclass(frozen=True, slots=True)
class OracleMigration:
    version: str
    name: str
    source: str

    @property
    def checksum(self):
        return sha256(self.source.encode("utf-8")).hexdigest()


def load_migrations() -> tuple[OracleMigration, ...]:
    """Slash-delimited native statements, in explicit dependency order.

    Each packaged statement has its own receipt. PL/SQL bodies are retained
    whole; this is neither a SQL translator nor an arbitrary script executor.
    """
    root = resources.files("branespace.data_layer.oracle.migrations")
    expected = {name + ".sql" for name in _SOURCES} | {
        "substrate/structured_content.sql",
        "relevance/message_vectors.sql",
        "substrate/memory_corpus.sql",
        "extensions/record_fields.sql",
    }
    actual = {
        group.name + "/" + item.name
        for group in root.iterdir()
        if group.is_dir() and group.name != "__pycache__"
        for item in group.iterdir()
        if item.is_file() and item.name.endswith(".sql")
    }
    if actual != expected:
        raise CoreStorageUnavailable("Oracle migration resource inventory differs.")
    result = []
    for group_number, name in enumerate(_SOURCES, 1):
        source = root.joinpath(name + ".sql").read_text(encoding="utf-8")
        if not source or len(source.encode("utf-8")) > 1024 * 1024:
            raise CoreStorageUnavailable("Oracle migration resource is invalid.")
        statements = tuple(value.strip() for value in source.split("\n/\n") if value.strip())
        for number, statement in enumerate(statements, 1):
            result.append(OracleMigration(f"{group_number:04d}.{number:04d}", name, statement))
    # The generated guards are native schema, included in the exact manifest.
    # The mutation clock must cover every table, including operator metadata.
    from branespace.data_layer.oracle.database.change_tracking import change_tracking_statements

    for number, statement in enumerate(
        change_tracking_statements(tables=_LEGACY_SUBSTRATE_TABLES), 1
    ):
        result.append(
            OracleMigration(f"{len(_SOURCES) + 1:04d}.{number:04d}", "mutation-clock", statement)
        )
    # Append after the immutable legacy mutation-clock cohort. Adding tables
    # must not renumber or rehash already-applied native DDL receipts.
    source = root.joinpath("substrate/structured_content.sql").read_text(encoding="utf-8")
    if not source or len(source.encode("utf-8")) > 1024 * 1024:
        raise CoreStorageUnavailable("Oracle content migration resource is invalid.")
    statements = tuple(value.strip() for value in source.split("\n/\n") if value.strip())
    guards = change_tracking_statements(tables=_STRUCTURED_CONTENT_TABLES)
    for index, statement in enumerate((*statements, *guards), 1):
        result.append(
            OracleMigration(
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
            OracleMigration(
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
            OracleMigration(
                f"{len(_SOURCES) + 4:04d}.{index:04d}", "substrate/memory_corpus", statement
            )
        )
    source = root.joinpath("extensions/record_fields.sql").read_text(encoding="utf-8")
    if not source or len(source.encode("utf-8")) > 1024 * 1024:
        raise CoreStorageUnavailable("Record field migration resource is invalid.")
    statements = tuple(value.strip() for value in source.split("\n/\n") if value.strip())
    for index, statement in enumerate(
        (*statements, *change_tracking_statements(tables=_RECORD_FIELD_TABLES)), 1
    ):
        result.append(
            OracleMigration(
                f"{len(_SOURCES) + 5:04d}.{index:04d}", "extensions/record_fields", statement
            )
        )
    return tuple(result)


def manifest_digest(migrations=None) -> str:
    selected = load_migrations() if migrations is None else migrations
    payload = [(item.version, item.name, item.checksum) for item in selected]
    return sha256(json.dumps(payload, separators=(",", ":")).encode("utf-8")).hexdigest()


def require_migration_history(connection, *, complete, migrations=None):
    selected = load_migrations() if migrations is None else migrations
    observed = rows(
        connection,
        "SELECT version, name, checksum, outcome FROM core_schema_migrations ORDER BY version",
    )
    if len(observed) > len(selected) or (complete and len(observed) != len(selected)):
        raise CoreStorageUnavailable("Oracle schema requires explicit maintenance.")
    for record, item in zip(observed, selected, strict=False):
        if record != {
            "version": item.version,
            "name": item.name,
            "checksum": item.checksum,
            "outcome": "applied",
        }:
            raise CoreStorageUnavailable("Oracle DDL history differs or requires explicit repair.")
    return selected[len(observed) :]


def require_valid_objects(connection):
    invalid = rows(
        connection,
        "SELECT object_name FROM user_objects WHERE status <> 'VALID' FETCH FIRST 1 ROW ONLY",
    )
    if invalid:
        # CREATE TRIGGER can succeed at the protocol level with compilation
        # errors. Such an object is not an applied migration.
        raise CoreStorageUnavailable("Oracle schema contains an invalid native object.")


def run_forward_migrations(connection, *, require_custody, migrations=None) -> int:
    """The native initialization/maintenance owner retains exclusion across commits."""
    require_custody()
    if connection.transaction_in_progress:
        raise CoreStorageUnavailable("Oracle DDL cannot run inside an application transaction.")
    pending = require_migration_history(connection, complete=False, migrations=migrations)
    for item in pending:
        require_custody()
        execute(
            connection,
            "INSERT INTO core_schema_migrations (version,name,checksum,outcome) "
            "VALUES (:version,:name,:checksum,'started')",
            {"version": item.version, "name": item.name, "checksum": item.checksum},
        )
        connection.commit()
        # Any lost acknowledgement retains 'started', even if Oracle actually
        # applied the DDL. Recovery must verify it; no automatic retry follows.
        execute(connection, item.source)
        require_valid_objects(connection)
        require_custody()
        if (
            execute(
                connection,
                "UPDATE core_schema_migrations SET outcome='applied' "
                "WHERE version=:version AND checksum=:checksum AND outcome='started'",
                {"version": item.version, "checksum": item.checksum},
            )
            != 1
        ):
            raise CoreStorageUnavailable("Oracle DDL receipt is unavailable.")
        connection.commit()
    require_migration_history(connection, complete=True, migrations=migrations)
    require_readable_schema_after_ddl(connection, require_custody=require_custody)
    return len(pending)


def require_readable_schema_after_ddl(connection, *, require_custody, tables=None):
    """Settle fresh read snapshots after DDL, without replaying any mutation."""
    from branespace.data_layer.oracle.database.catalog import identifier
    from branespace.data_layer.oracle.database.connection import _SUBSTRATE_TABLES
    from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork

    table_names = tuple(
        identifier(name) for name in sorted(_SUBSTRATE_TABLES if tables is None else tables)
    )
    deadline = time.monotonic() + 5
    original_timeout = connection.call_timeout
    transactions = OracleUnitOfWork(connection, readonly=True)
    try:
        while True:
            require_custody()
            try:
                with transactions.read_snapshot():
                    for table in table_names:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise CoreStorageUnavailable("Oracle schema read readiness timed out.")
                        connection.call_timeout = min(
                            original_timeout or 5000, max(1, int(remaining * 1000))
                        )
                        rows(connection, f"SELECT 1 FROM {table} FETCH FIRST 1 ROW ONLY")
                return
            except DatabaseError as error:
                if error.args[0].code != 1466 or time.monotonic() >= deadline:
                    raise
                # The read scope rolled back. Only a new read snapshot retries;
                # migration receipts and DDL remain outside this loop.
                time.sleep(min(0.05, max(0, deadline - time.monotonic())))
    finally:
        connection.call_timeout = original_timeout


def confirm_migration_repair(connection, version, checksum, verify, *, require_custody):
    """Explicit operator readback of the one unsettled packaged statement.

    The trusted maintenance caller supplies a concrete native postcondition;
    this never executes or retries the migration source. Mere object existence
    is not proof that its full definition matches the checksummed statement.
    """
    require_custody()
    if connection.transaction_in_progress:
        raise CoreStorageUnavailable("Oracle repair cannot commit an application transaction.")
    migrations = load_migrations()
    observed = rows(
        connection,
        "SELECT version,name,checksum,outcome FROM core_schema_migrations ORDER BY version",
    )
    if not observed or len(observed) > len(migrations):
        raise CoreStorageUnavailable("Oracle repair has no exact pending migration.")
    for index, record in enumerate(observed):
        item = migrations[index]
        if record != {
            "version": item.version,
            "name": item.name,
            "checksum": item.checksum,
            "outcome": "started" if index == len(observed) - 1 else "applied",
        }:
            raise CoreStorageUnavailable("Oracle repair migration prefix differs.")
    pending = migrations[len(observed) - 1]
    if (version, checksum) != (pending.version, pending.checksum) or verify() is not True:
        raise CoreStorageUnavailable("Oracle migration repair has not been proved.")
    require_valid_objects(connection)
    require_custody()
    if connection.transaction_in_progress:
        raise CoreStorageUnavailable("Oracle repair verification left an active transaction.")
    if (
        execute(
            connection,
            (
                "UPDATE core_schema_migrations SET outcome='applied' WHERE version=:version "
                "AND checksum=:checksum AND outcome='started'"
            ),
            {"version": version, "checksum": checksum},
        )
        != 1
    ):
        raise CoreStorageUnavailable("Oracle repair receipt changed before publication.")
    connection.commit()


@dataclass(frozen=True, slots=True)
class OracleRecoverySource:
    migration_digest: str
    catalog_digest: str
    tables: tuple[str, ...]
    transformations: tuple[CoreStorageMigration, ...]

    @property
    def catalog_profile(self):
        return dict(
            schema_version=1,
            oracle_major=23,
            migration_digest=self.migration_digest,
            catalog_digest=self.catalog_digest,
            tables=list(self.tables),
        )


# Exact release-owned declarations; a prefix alone never authorizes recovery.
APPROVED_RECOVERY_SOURCES: tuple[OracleRecoverySource, ...] = ()


@dataclass(frozen=True, slots=True)
class OracleRecoveryCatalog:
    declaration: OracleRecoverySource
    source: tuple[OracleMigration, ...]
    target: tuple[OracleMigration, ...]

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
        raise CoreStorageUnavailable("Oracle backup has no declared forward schema recovery route.")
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
        raise CoreStorageUnavailable("Oracle recovery declarations differ from trusted migrations.")
    return OracleRecoveryCatalog(source, target[:count], target)
