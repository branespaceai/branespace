"""Checksummed SQLServer DDL with retained started receipts, never blind replay."""

import json
from dataclasses import asdict, dataclass
from hashlib import sha256

from branespace.data_layer.common.native_files import resources
from branespace.data_layer.sqlserver.database.statements import execute, rows
from branespace.data_layer.sqlserver.transactions.unit_of_work import in_transaction
from branespace.kernel.domain.substrate.storage import (
    CoreStorageUnavailable,
    storage_payload_digest,
)
from branespace.plugin_api.infrastructure.maintenance_v1 import CoreStorageMigration

_SOURCES = (
    "baseline/0001_substrate",
    "baseline/0002_conversations",
    "baseline/0003_operations",
    "baseline/0004_relevance",
    "baseline/0005_management",
    "baseline/0006_structured_content",
    "baseline/0007_vectors_records",
    "baseline/0008_guards_execution",
    "baseline/0009_guards_turn_authority",
    "baseline/0010_guards_projection_transitions",
    "baseline/0011_guards_projection_integrity",
    "baseline/0012_guards_substrate",
    "baseline/0013_guards_memory_settings",
    "baseline/0014_mutation_clock",
    "context/0015_context_compaction",
    "oauth/0016_oauth_registration_current",
    "oauth/0017_oauth_recipient_index",
    "oauth/0018_remote_source_current",
    "oauth/0019_oauth_ceremony_current",
    "substrate/0020_current_admission",
    "lifecycle/0021_plugin_activation_current",
    "oauth/0022_oauth_refresh_grant_current",
    "oauth/0023_oauth_resource_current",
    "agents/0024_routing_profile_current",
    "substrate/0025_schema_current",
    "substrate/0026_identity_space_index",
    "relevance/0027_message_source_state",
    "substrate/0028_retained_fact_heads",
    "substrate/0029_settings_fact_state",
    "substrate/0030_fail_closed_mutation_tracking",
    "substrate/0031_record_guard_atomicity",
    "substrate/0032_atomic_after_guards",
    "context/0033_context_operation_lookup",
    "agents/0034_schedule_current_heads",
    "relevance/0035_vector_artifact_membership",
    "agents/0036_current_intake_heads",
    "substrate/0037_notification_projection_state",
    "relevance/0038_projection_source_coordinate",
    "relevance/0039_projection_plugin_latest",
    "relevance/0040_projection_physical_selectors",
    "relevance/0041_projection_selector_custody",
    "relevance/0042_multimodal_vector_spaces",
    "relevance/0043_message_raster_facets",
    "relevance/0044_projection_no_entry",
    "agents/0045_turn_work_heads",
    "agents/0046_worker_wake_heads",
    "substrate/0047_corpus_revision_heads",
    "substrate/0048_event_correlations",
    "agents/0049_agent_relation_targets",
    "substrate/0050_queue_event_locators",
    "agents/0051_input_inventory_changes",
    "agents/0052_recovery_owner_lookup",
    "context/0053_generation_evidence_lookup",
    "agents/0054_routing_request_lookup",
)

# INSTEAD OF validation guards retain their existing savepoint behavior. An
# AFTER trigger failure must abort its already-applied source writes, including
# mutation clocks, dependency heads, and immutable projection guards.


@dataclass(frozen=True, slots=True)
class SQLServerMigration:
    version: str
    name: str
    source: str

    @property
    def checksum(self):
        return sha256(self.source.encode()).hexdigest()


def load_migrations() -> tuple[SQLServerMigration, ...]:
    """Immutable fresh-install SQL; each native statement retains its own receipt."""
    root = resources.files("branespace.data_layer.sqlserver.migrations")
    expected = {name + ".sql" for name in _SOURCES}
    actual = set()
    for entry in root.iterdir():
        if entry.name == "__pycache__" and entry.is_dir():
            continue
        if entry.is_file() and not entry.name.endswith(".sql"):
            continue
        if entry.name not in {name.split("/", 1)[0] for name in expected} or not entry.is_dir():
            raise CoreStorageUnavailable("SQLServer migration resource inventory differs.")
        for item in entry.iterdir():
            if not item.is_file():
                raise CoreStorageUnavailable("SQLServer migration resource inventory differs.")
            if item.name.endswith(".sql"):
                actual.add(entry.name + "/" + item.name)
    if actual != expected:
        raise CoreStorageUnavailable("SQLServer migration resource inventory differs.")
    result = []
    for name in _SOURCES:
        version = name.rsplit("/", 1)[1].split("_", 1)[0]
        source = root.joinpath(name + ".sql").read_text(encoding="utf-8")
        if not source or len(source.encode("utf-8")) > 1024 * 1024:
            raise CoreStorageUnavailable("SQLServer migration resource is invalid.")
        for index, statement in enumerate(
            (value.strip() for value in source.split("\n/\n") if value.strip()), 1
        ):
            result.append(SQLServerMigration(f"{version}.{index:04d}", name, statement))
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
    migrations = load_migrations() if migrations is None else tuple(migrations)
    pending = require_migration_history(connection, complete=False, migrations=migrations)
    if pending:
        from branespace.data_layer.common.transactions.schema_current.maintenance import invalidate

        invalidate(connection, "sqlserver")
    for item in pending:
        _require_operator_scope(connection, require_custody)
        if item.name == "substrate/0031_record_guard_atomicity":
            from branespace.data_layer.sqlserver.extensions.record_recovery import (
                preflight_guard_revision,
            )

            preflight_guard_revision(connection)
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
    if any(item.name.endswith("plugin_activation_current") for item in migrations):
        from branespace.data_layer.sqlserver.extensions.plugins import (
            complete_activation_projection,
        )

        complete_activation_projection(connection, require_custody=require_custody)
    if any(item.name.endswith("oauth_ceremony_current") for item in migrations):
        from branespace.data_layer.common.authorization_journal.ceremony.projection.backfill import (
            complete_projection,
        )

        complete_projection(connection, dialect="sqlserver", require_custody=require_custody)
    if any(item.name.endswith("oauth_resource_current") for item in migrations):
        from branespace.data_layer.common.authorization_journal.resource.current_projection import (
            complete_projection as complete_resource_projection,
        )

        complete_resource_projection(
            connection, dialect="sqlserver", require_custody=require_custody
        )
    if any(item.name.endswith("routing_profile_current") for item in migrations):
        from branespace.data_layer.common.agent_custody.routing_profiles.maintenance import (
            complete_projection as complete_routing_projection,
        )

        complete_routing_projection(
            connection, dialect="sqlserver", require_custody=require_custody
        )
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
