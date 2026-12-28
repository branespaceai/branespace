"""Checksummed MySQL DDL with retained started receipts, never blind replay."""

import json
from dataclasses import asdict, dataclass
from hashlib import sha256

from branespace.data_layer.common.native_files import resources
from branespace.data_layer.mysql.database.connection import _SUBSTRATE_TABLES
from branespace.data_layer.mysql.database.statements import execute, rows
from branespace.data_layer.mysql.transactions.unit_of_work import in_transaction
from branespace.kernel.domain.substrate.storage import (
    CoreStorageUnavailable,
    storage_payload_digest,
)
from branespace.kernel.ports.infrastructure.maintenance import CoreStorageMigration

_SOURCES = (
    "baseline/0001_substrate",
    "baseline/0002_conversations",
    "baseline/0003_operations",
    "baseline/0004_challenges",
    "baseline/0005_relevance",
    "baseline/0006_projections",
    "baseline/0007_configuration",
    "baseline/0008_management",
    "baseline/0009_structured_content",
    "baseline/0010_vectors_records",
    "baseline/0011_mutation_clock",
    "context/0012_context_compaction",
    "oauth/0013_oauth_registration_current",
    "oauth/0014_oauth_recipient_index",
    "oauth/0015_remote_source_current",
    "oauth/0016_oauth_ceremony_current",
    "substrate/0017_current_admission",
    "lifecycle/0018_plugin_activation_current",
    "oauth/0019_oauth_refresh_grant_current",
    "oauth/0020_oauth_resource_current",
    "agents/0021_routing_profile_current",
    "substrate/0022_schema_current",
    "substrate/0023_identity_space_index",
    "relevance/0024_message_source_state",
    "substrate/0025_identity_grant_fact_state",
    "substrate/0026_settings_fact_state",
    "context/0027_context_operation_lookup",
    "agents/0028_schedule_current_heads",
    "relevance/0029_vector_artifacts",
    "agents/0030_current_intake_heads",
    "substrate/0031_notification_projection_state",
    "relevance/0032_projection_plugin_latest",
    "relevance/0033_multimodal_vector_spaces",
    "relevance/0034_message_raster_facets",
    "relevance/0035_projection_no_entry",
    "agents/0036_turn_work_heads",
    "agents/0037_worker_wake_heads",
    "substrate/0038_corpus_revision_heads",
    "substrate/0039_event_correlations",
    "agents/0040_agent_relation_targets",
    "substrate/0041_queue_event_locators",
    "agents/0042_input_inventory_changes",
    "agents/0043_recovery_owner_lookup",
    "context/0044_generation_evidence_lookup",
    "agents/0045_routing_request_lookup",
    "commands/0046_relation_projection_batch",
    "commands/0047_pending_input_transition",
    "commands/0048_single_move_lifecycle",
    "commands/0049_pending_input_handoff",
    "commands/0050_ordered_graph_command",
    "commands/0051_personal_turn_transition",
    "publications/0052_notification_publication",
    "publications/0053_personal_turn_acceptance",
    "publications/0054_message_graph_publication",
    "publications/0055_presented_turn_acceptance",
    "publications/0056_personal_turn_message",
    "publications/0057_pending_input_publication",
    "commands/0058_sequential_parent_commands",
    "publications/0059_queued_turn_message",
    "publications/0060_queued_turn_answer",
    "commands/0061_routing_attempt_command",
    "publications/0062_reserved_queued_turn",
    "publications/0063_notification_graph_publication",
    "commands/0064_sequential_move",
    "commands/0065_start_single_move",
    "commands/0066_oauth_resource_projection",
    "commands/0067_model_move_completion",
    "commands/0068_personal_turn_collation",
)

# The same migration inventory governs recovery inspection and runtime grants.
COMMAND_PROCEDURES = {
    "commands/0046_relation_projection_batch": "core_project_relations",
    "commands/0047_pending_input_transition": "core_advance_personal_input",
    "commands/0048_single_move_lifecycle": "core_single_move",
    "commands/0049_pending_input_handoff": "core_link_personal_input",
    "commands/0050_ordered_graph_command": "core_write_ordered_graph",
    "commands/0051_personal_turn_transition": "core_transition_personal_turn",
    "commands/0052_notification_publication": "core_publish_notification",
    "commands/0053_personal_turn_acceptance": "core_accept_personal_turn",
    "commands/0054_message_graph_publication": "core_publish_message_graph",
    "commands/0055_presented_turn_acceptance": "core_accept_presented_turn",
    "commands/0056_personal_turn_message": "core_publish_turn_message",
    "commands/0057_pending_input_publication": "core_publish_pending_input",
    "commands/0058_sequential_parent_commands": "core_sequential_parents",
    "commands/0059_queued_turn_message": "core_publish_queued_turn_message",
    "commands/0060_queued_turn_answer": "core_publish_queued_turn_answer",
    "commands/0061_routing_attempt_command": "core_write_routing_attempt",
    "commands/0062_reserved_queued_turn": "core_publish_reserved_queued_turn",
    "commands/0063_notification_graph_publication": "core_publish_notification_graph",
    "commands/0064_sequential_move": "core_sequential_move",
    "commands/0065_start_single_move": "core_start_single_move",
    "commands/0066_oauth_resource_projection": "core_project_oauth_resource_event",
    "commands/0067_model_move_completion": "core_complete_model_move",
}


@dataclass(frozen=True, slots=True)
class MySQLMigration:
    version: str
    name: str
    source: str

    @property
    def checksum(self):
        return sha256(self.source.encode()).hexdigest()


def load_migrations() -> tuple[MySQLMigration, ...]:
    """Immutable fresh-install SQL; each native statement retains its own receipt."""
    root = resources.files("branespace.data_layer.mysql.migrations")
    expected = {name + ".sql" for name in _SOURCES}
    actual = set()
    for entry in root.iterdir():
        if entry.name == "__pycache__" and entry.is_dir():
            continue
        if entry.is_file() and not entry.name.endswith(".sql"):
            continue
        if entry.name not in {name.split("/", 1)[0] for name in expected} or not entry.is_dir():
            raise CoreStorageUnavailable("MySQL migration resource inventory differs.")
        for item in entry.iterdir():
            if not item.is_file():
                raise CoreStorageUnavailable("MySQL migration resource inventory differs.")
            if item.name.endswith(".sql"):
                actual.add(entry.name + "/" + item.name)
    if actual != expected:
        raise CoreStorageUnavailable("MySQL migration resource inventory differs.")
    result = []
    for name in _SOURCES:
        version = name.rsplit("/", 1)[1].split("_", 1)[0]
        source = root.joinpath(name + ".sql").read_text(encoding="utf-8")
        # Existing migration receipts bind their original logical name and checksum.
        receipt_name = name
        if name.startswith("publications/"):
            receipt_name = "commands/" + name.removeprefix("publications/")
        if not source or len(source.encode("utf-8")) > 1024 * 1024:
            raise CoreStorageUnavailable("MySQL migration resource is invalid.")
        for index, statement in enumerate(
            (value.strip() for value in source.split("\n/\n") if value.strip()), 1
        ):
            result.append(MySQLMigration(f"{version}.{index:04d}", receipt_name, statement))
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
    migrations = load_migrations() if migrations is None else tuple(migrations)
    pending = require_migration_history(connection, complete=False, migrations=migrations)
    if pending:
        from branespace.data_layer.common.transactions.schema_current.maintenance import invalidate

        invalidate(connection, "mysql")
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
    if any(item.name.endswith("plugin_activation_current") for item in migrations):
        from branespace.data_layer.mysql.extensions.plugins import complete_activation_projection

        complete_activation_projection(connection, require_custody=require_custody)
    if any(item.name.endswith("oauth_ceremony_current") for item in migrations):
        from branespace.data_layer.common.authorization_journal.ceremony.projection.backfill import (
            complete_projection,
        )

        complete_projection(connection, dialect="mysql", require_custody=require_custody)
    if any(item.name.endswith("oauth_resource_current") for item in migrations):
        from branespace.data_layer.common.authorization_journal.resource.current_projection import (
            complete_projection as complete_resource_projection,
        )

        complete_resource_projection(connection, dialect="mysql", require_custody=require_custody)
    if any(item.name.endswith("routing_profile_current") for item in migrations):
        from branespace.data_layer.common.agent_custody.routing_profiles.maintenance import (
            complete_projection as complete_routing_projection,
        )

        complete_routing_projection(connection, dialect="mysql", require_custody=require_custody)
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


# Same table inventory as Hotfix 6. Only the two procedure definitions change.
TURN_COLLATION_MIGRATIONS = (
    CoreStorageMigration(
        "0068.0001",
        "commands/0068_personal_turn_collation",
        "f57444f21f059976c061facba2ee3e9918a04826641dc0de048f66923436d6a7",
    ),
    CoreStorageMigration(
        "0068.0002",
        "commands/0068_personal_turn_collation",
        "d8fd75b87aa6d67b3e4b56dd6a3c4561c89f99404a13e13b3036248108428bf9",
    ),
    CoreStorageMigration(
        "0068.0003",
        "commands/0068_personal_turn_collation",
        "361979fe8c9046a0e68257a5ab0f8cf5926184a91fced9be67ae0acbc2d2a861",
    ),
    CoreStorageMigration(
        "0068.0004",
        "commands/0068_personal_turn_collation",
        "fe1297440a11d2952ef512d2efa64c664df20605ec343227901eaecbd83aa7f5",
    ),
)
APPROVED_RECOVERY_SOURCES = (
    MySQLRecoverySource(
        "1eb0bfaaa1faf7b756ede0c67de3ccba5766433d3544c2297f16bdfc0e719fa5",
        "6d3ebf58e343be2f9ad21562bd022149f373b175be959fa1d7abf31f0900dc80",
        tuple(sorted(_SUBSTRATE_TABLES)),
        TURN_COLLATION_MIGRATIONS,
    ),
)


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
