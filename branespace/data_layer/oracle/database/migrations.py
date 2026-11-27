"""Exact Oracle migration resources and durable, nontransactional DDL receipts.

Oracle DDL commits implicitly. A started receipt therefore requires explicit
operator reconciliation; it is never treated as a rolled-back statement.
"""

import json
import time
from dataclasses import asdict, dataclass
from hashlib import sha256

from oracledb import DatabaseError

from branespace.data_layer.common.native_files import resources
from branespace.data_layer.oracle.database.statements import execute, rows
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
    "baseline/0005_projections",
    "baseline/0006_configuration",
    "baseline/0007_management",
    "baseline/0008_structured_content",
    "baseline/0009_vectors_records",
    "baseline/0010_mutation_clock",
    "context/0011_context_compaction",
    "oauth/0012_oauth_registration_current",
    "oauth/0013_oauth_recipient_index",
    "oauth/0014_remote_source_current",
    "oauth/0015_oauth_ceremony_current",
    "substrate/0016_current_admission",
    "lifecycle/0017_plugin_activation_current",
    "oauth/0018_oauth_refresh_grant_current",
    "oauth/0019_oauth_resource_current",
    "agents/0020_routing_profile_current",
    "substrate/0021_schema_current",
    "substrate/0022_identity_space_index",
    "relevance/0023_message_source_state",
    "substrate/0024_retained_fact_heads",
    "substrate/0025_settings_fact_state",
    "relevance/0026_projection_source_coordinate",
    "context/0027_context_operation_lookup",
    "relevance/0028_source_guard_route",
    "agents/0029_schedule_current_heads",
    "relevance/0030_vector_artifacts",
    "agents/0031_current_intake_heads",
    "substrate/0032_notification_projection_state",
    "relevance/0033_projection_plugin_latest",
    "relevance/0034_multimodal_vector_spaces",
    "relevance/0035_message_raster_facets",
    "relevance/0036_projection_no_entry",
    "relevance/0037_message_vector_view_readonly",
    "relevance/0038_query_operation_lookup",
    "agents/0039_turn_creation_lookup",
    "agents/0040_run_event_lookup",
    "agents/0041_turn_work_heads",
    "agents/0042_worker_wake_heads",
    "agents/0043_worker_wake_progress",
    "agents/0044_catalog_operation_lookup",
    "agents/0045_context_summary_lookup",
    "substrate/0046_corpus_revision_heads",
    "substrate/0047_event_correlations",
    "agents/0048_agent_relation_targets",
    "substrate/0049_queue_event_locators",
    "agents/0050_input_inventory_changes",
    "agents/0051_recovery_owner_lookup",
    "context/0052_generation_evidence_lookup",
    "agents/0053_routing_request_lookup",
    "relevance/0054_message_embedding_spaces",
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
    """Immutable fresh-install SQL; each native statement retains its own receipt."""
    root = resources.files("branespace.data_layer.oracle.migrations")
    expected = {name + ".sql" for name in _SOURCES}
    actual = set()
    for entry in root.iterdir():
        if entry.name == "__pycache__" and entry.is_dir():
            continue
        if entry.is_file() and not entry.name.endswith(".sql"):
            continue
        if entry.name not in {name.split("/", 1)[0] for name in expected} or not entry.is_dir():
            raise CoreStorageUnavailable("Oracle migration resource inventory differs.")
        for item in entry.iterdir():
            if not item.is_file():
                raise CoreStorageUnavailable("Oracle migration resource inventory differs.")
            if item.name.endswith(".sql"):
                actual.add(entry.name + "/" + item.name)
    if actual != expected:
        raise CoreStorageUnavailable("Oracle migration resource inventory differs.")
    result = []
    for name in _SOURCES:
        version = name.rsplit("/", 1)[1].split("_", 1)[0]
        source = root.joinpath(name + ".sql").read_text(encoding="utf-8")
        if not source or len(source.encode("utf-8")) > 1024 * 1024:
            raise CoreStorageUnavailable("Oracle migration resource is invalid.")
        for index, statement in enumerate(
            (value.strip() for value in source.split("\n/\n") if value.strip()), 1
        ):
            result.append(OracleMigration(f"{version}.{index:04d}", name, statement))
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
    migrations = load_migrations() if migrations is None else tuple(migrations)
    pending = require_migration_history(connection, complete=False, migrations=migrations)
    if pending:
        from branespace.data_layer.common.transactions.schema_current.maintenance import invalidate

        invalidate(connection, "oracle")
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
    _materialize_core_segments(connection, require_custody=require_custody)
    require_readable_schema_after_ddl(connection, require_custody=require_custody)
    if any(item.name.endswith("plugin_activation_current") for item in migrations):
        from branespace.data_layer.oracle.extensions.plugins import complete_activation_projection

        complete_activation_projection(connection, require_custody=require_custody)
    if any(item.name.endswith("oauth_ceremony_current") for item in migrations):
        from branespace.data_layer.common.authorization_journal.ceremony.projection.backfill import (
            complete_projection,
        )

        complete_projection(connection, dialect="oracle", require_custody=require_custody)
    if any(item.name.endswith("oauth_resource_current") for item in migrations):
        from branespace.data_layer.common.authorization_journal.resource.current_projection import (
            complete_projection as complete_resource_projection,
        )

        complete_resource_projection(connection, dialect="oracle", require_custody=require_custody)
    if any(item.name.endswith("routing_profile_current") for item in migrations):
        from branespace.data_layer.common.agent_custody.routing_profiles.maintenance import (
            complete_projection as complete_routing_projection,
        )

        complete_routing_projection(connection, dialect="oracle", require_custody=require_custody)
    return len(pending)


def _materialize_core_segments(connection, *, require_custody):
    """Keep the first insert into any owned table from invalidating an open snapshot."""
    from branespace.data_layer.oracle.database.connection import _SUBSTRATE_TABLES

    require_custody()
    if connection.transaction_in_progress:
        raise CoreStorageUnavailable(
            "Oracle segment allocation requires an idle maintenance owner."
        )
    # Capture the owned names before the first implicit DDL commit. A later
    # maintenance visit skips every allocation Oracle has already acknowledged.
    names = tuple(sorted(_SUBSTRATE_TABLES))
    binds = ",".join(f":{index}" for index in range(1, len(names) + 1))
    execute(
        connection,
        "DECLARE TYPE table_names IS TABLE OF VARCHAR2(128); pending table_names; BEGIN "
        "IF SYS_CONTEXT('USERENV','CURRENT_SCHEMA') <> SYS_CONTEXT('USERENV','SESSION_USER') THEN "
        "RAISE_APPLICATION_ERROR(-20001,'Core segment allocation requires the schema owner'); END IF; "
        "SELECT table_name BULK COLLECT INTO pending FROM user_tables "
        f"WHERE segment_created='NO' AND table_name IN ({binds}) ORDER BY table_name; "
        "FOR i IN 1..pending.COUNT LOOP "
        """EXECUTE IMMEDIATE 'ALTER TABLE "' || pending(i) || '" ALLOCATE EXTENT'; """
        "END LOOP; END;",
        names,
    )
    require_custody()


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
