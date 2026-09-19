from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from branespace.app.runtime.plugins.manifest_io import (
    MAX_PLUGIN_MANIFEST_BYTES,
    load_plugin_manifest,
)
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import initialize_database
from branespace.data_layer.sqlite.extensions.plugins.migrations import (
    AppliedPluginMigration,
    PluginMigration,
    applied_plugin_migrations,
    load_plugin_migrations,
    plugin_database_path,
)
from branespace.kernel.domain.extensions.plugins import (
    ManifestValidationPhase,
    PluginLifecycleState,
    PluginManifest,
    validate_identifier,
    validate_non_empty_string,
    validate_version,
)
from branespace.kernel.domain.extensions.runtime_artifacts import (
    validate_runtime_artifact_digest,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest

PROOF_MIGRATION_RELATIVE_PATH = "migrations/0001_projection_provider.sql"
PROOF_UNLOADED_ENTRYPOINT = "memory_gate_a_unloaded_provider:register"
MAX_PROOF_MIGRATION_SQL_BYTES = 1_048_576


class MemoryGateALifecycleProofError(RuntimeError):
    """Raised when the test-only provider lifecycle cannot be sealed exactly."""


@dataclass(frozen=True, slots=True)
class MigrationOnlyProviderSource:
    plugin_id: str
    name: str
    version: str
    source_root: Path
    plugin_root: Path
    manifest_path: Path
    migration_path: Path
    migration_sql_digest: str

    def __post_init__(self) -> None:
        _validate_source_identity(self.plugin_id, self.name, self.version)
        _require_exact_directory("source_root", self.source_root)
        _require_exact_directory("plugin_root", self.plugin_root)
        _require_exact_regular_file("manifest_path", self.manifest_path)
        _require_exact_regular_file("migration_path", self.migration_path)
        validate_runtime_artifact_digest(
            self.migration_sql_digest,
            field_name="migration_sql_digest",
        )
        if self.plugin_root.parent != self.source_root:
            raise MemoryGateALifecycleProofError("plugin_root must be inside source_root.")
        if self.plugin_root.name != self.plugin_id:
            raise MemoryGateALifecycleProofError("plugin_root must be named by plugin_id.")
        if self.manifest_path != self.plugin_root / "plugin.json":
            raise MemoryGateALifecycleProofError("manifest_path does not match the proof layout.")
        if self.migration_path != self.plugin_root / PROOF_MIGRATION_RELATIVE_PATH:
            raise MemoryGateALifecycleProofError("migration_path does not match the proof layout.")


@dataclass(frozen=True, slots=True)
class SealedProviderActivationEvidence:
    plugin_id: str
    name: str
    version: str
    manifest_path: Path
    manifest_digest: str
    runtime_artifact_revision: str | None
    plugin_database_path: Path
    migration_sql_digest: str

    def __post_init__(self) -> None:
        _validate_source_identity(self.plugin_id, self.name, self.version)
        _require_exact_regular_file("manifest_path", self.manifest_path)
        validate_runtime_artifact_digest(self.manifest_digest, field_name="manifest_digest")
        if self.runtime_artifact_revision is not None:
            validate_runtime_artifact_digest(
                self.runtime_artifact_revision,
                field_name="runtime_artifact_revision",
            )
        _require_exact_regular_file("plugin_database_path", self.plugin_database_path)
        validate_runtime_artifact_digest(
            self.migration_sql_digest,
            field_name="migration_sql_digest",
        )


def create_migration_only_provider_source(
    *,
    temporary_root: Path,
    plugin_id: str,
    name: str,
    version: str,
    migration_sql: str,
) -> MigrationOnlyProviderSource:
    """Create one external-runtime-free provider manifest under a caller-owned temp root.

    Current activation validation requires a non-empty Python entrypoint for a
    migration-declaring manifest. The fixed target here is deliberately absent and is
    never imported: the proof provider callable remains an independently supplied
    fixture, while this source exists only to exercise install/enable/activate and
    ADR-013 migration custody.
    """

    normalized_id, normalized_name, normalized_version = _validate_source_identity(
        plugin_id,
        name,
        version,
    )
    root = _require_exact_directory("temporary_root", temporary_root)
    normalized_migration = PluginMigration(
        migration_path=PROOF_MIGRATION_RELATIVE_PATH,
        sql=_bounded_migration_sql(migration_sql),
    )
    manifest_value = _migration_only_manifest_value(
        plugin_id=normalized_id,
        name=normalized_name,
        version=normalized_version,
    )
    PluginManifest.from_mapping(manifest_value)
    try:
        manifest_bytes = (
            json.dumps(manifest_value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        ).encode("utf-8")
    except UnicodeEncodeError as exc:
        raise MemoryGateALifecycleProofError(
            "provider manifest must contain only Unicode scalar values."
        ) from exc
    if len(manifest_bytes) > MAX_PLUGIN_MANIFEST_BYTES:
        raise MemoryGateALifecycleProofError("proof provider manifest exceeds the Core limit.")

    source_root = root / "plugin-sources"
    if source_root.exists():
        _require_exact_directory("source_root", source_root)
    else:
        source_root.mkdir()
    plugin_root = source_root / normalized_id
    try:
        plugin_root.mkdir()
    except FileExistsError as exc:
        raise MemoryGateALifecycleProofError(
            f"proof provider source already exists for {normalized_id}."
        ) from exc

    migration_path = plugin_root / PROOF_MIGRATION_RELATIVE_PATH
    migration_path.parent.mkdir()
    _write_exclusive(migration_path, normalized_migration.sql.encode("utf-8") + b"\n")

    manifest_path = plugin_root / "plugin.json"
    _write_exclusive(manifest_path, manifest_bytes)

    source = MigrationOnlyProviderSource(
        plugin_id=normalized_id,
        name=normalized_name,
        version=normalized_version,
        source_root=source_root,
        plugin_root=plugin_root,
        manifest_path=manifest_path,
        migration_path=migration_path,
        migration_sql_digest="sha256:" + normalized_migration.checksum,
    )
    _require_source_manifest(source)
    return source


def initialize_and_activate_migration_only_provider(
    *,
    home: Path,
    source: MigrationOnlyProviderSource,
    actor_id: str | None = None,
) -> SealedProviderActivationEvidence:
    """Initialize a home and traverse the real install/enable/activate service path."""

    if type(source) is not MigrationOnlyProviderSource:
        raise MemoryGateALifecycleProofError(
            "source must be an exact MigrationOnlyProviderSource value."
        )
    manifest = _require_source_manifest(source)
    expected_manifest_digest = manifest_contract_digest(manifest)

    app_home = ensure_home(home)
    initialize_database(app_home)
    installed = install_plugin(
        home=app_home,
        plugin_id=source.plugin_id,
        plugin_source_roots=(source.source_root,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        actor_id=actor_id,
    )
    if (
        installed.plugin_id != source.plugin_id
        or installed.name != source.name
        or installed.version != source.version
        or installed.state != PluginLifecycleState.INSTALLED.value
        or installed.enabled
        or installed.already_installed
        or installed.release_replaced
    ):
        raise MemoryGateALifecycleProofError("fresh provider installation evidence mismatched.")

    enabled = enable_plugin(
        home=app_home,
        plugin_id=source.plugin_id,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        actor_id=actor_id,
    )
    if (
        enabled.plugin_id != source.plugin_id
        or enabled.name != source.name
        or enabled.version != source.version
        or enabled.state != PluginLifecycleState.ENABLED.value
        or not enabled.enabled
        or not enabled.changed
    ):
        raise MemoryGateALifecycleProofError("provider enablement evidence mismatched.")

    activated = activate_plugin(
        home=app_home,
        plugin_id=source.plugin_id,
        plugin_source_roots=(source.source_root,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        actor_id=actor_id,
    )
    if (
        not activated.activated
        or activated.already_activated
        or not activated.event_appended
        or activated.plugin_id != source.plugin_id
        or activated.name != source.name
        or activated.version != source.version
        or activated.manifest_path != str(source.manifest_path)
        or activated.manifest_digest != expected_manifest_digest
        or activated.runtime_artifact_revision is not None
        or activated.failure_code is not None
        or activated.failure_detail is not None
    ):
        raise MemoryGateALifecycleProofError("provider activation evidence mismatched.")

    if manifest_contract_digest(_require_source_manifest(source)) != expected_manifest_digest:
        raise MemoryGateALifecycleProofError("provider manifest changed during activation.")

    database_file = plugin_database_path(app_home, plugin_id=source.plugin_id)
    _require_exact_regular_file("plugin_database_path", database_file)
    _require_exact_migration_ledger(
        database_file=database_file,
        source=source,
        manifest_digest=expected_manifest_digest,
    )
    return SealedProviderActivationEvidence(
        plugin_id=source.plugin_id,
        name=source.name,
        version=source.version,
        manifest_path=source.manifest_path,
        manifest_digest=expected_manifest_digest,
        runtime_artifact_revision=activated.runtime_artifact_revision,
        plugin_database_path=database_file,
        migration_sql_digest=source.migration_sql_digest,
    )


def _migration_only_manifest_value(
    *,
    plugin_id: str,
    name: str,
    version: str,
) -> dict[str, object]:
    return {
        "id": plugin_id,
        "name": name,
        "version": version,
        "type": "feature",
        "entrypoints": {"python": PROOF_UNLOADED_ENTRYPOINT},
        "capabilities": {"provides": [], "requires": []},
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [PROOF_MIGRATION_RELATIVE_PATH],
        "settings_schema": {},
    }


def _require_source_manifest(source: MigrationOnlyProviderSource) -> PluginManifest:
    manifest = load_plugin_manifest(
        source.manifest_path,
        phase=ManifestValidationPhase.ACTIVATION,
    )
    expected = PluginManifest.from_mapping(
        _migration_only_manifest_value(
            plugin_id=source.plugin_id,
            name=source.name,
            version=source.version,
        )
    )
    if manifest != expected:
        raise MemoryGateALifecycleProofError("provider source manifest shape mismatched.")
    migrations = load_plugin_migrations(
        plugin_root=source.plugin_root,
        migration_paths=manifest.migrations,
    )
    if (
        len(migrations) != 1
        or migrations[0].migration_path != PROOF_MIGRATION_RELATIVE_PATH
        or "sha256:" + migrations[0].checksum != source.migration_sql_digest
    ):
        raise MemoryGateALifecycleProofError("provider source migration changed.")
    return manifest


def _require_exact_migration_ledger(
    *,
    database_file: Path,
    source: MigrationOnlyProviderSource,
    manifest_digest: str,
) -> None:
    with closing(
        sqlite3.connect(
            f"{database_file.as_uri()}?mode=ro",
            uri=True,
            isolation_level=None,
            cached_statements=0,
        )
    ) as connection:
        connection.row_factory = sqlite3.Row
        migrations = applied_plugin_migrations(connection)
    if len(migrations) != 1:
        raise MemoryGateALifecycleProofError("provider migration ledger is not exact.")
    applied: AppliedPluginMigration = migrations[0]
    if (
        applied.sequence != 1
        or applied.migration_path != PROOF_MIGRATION_RELATIVE_PATH
        or applied.name != Path(PROOF_MIGRATION_RELATIVE_PATH).stem
        or applied.checksum != source.migration_sql_digest.removeprefix("sha256:")
        or applied.plugin_id != source.plugin_id
        or applied.plugin_version != source.version
        or applied.manifest_digest != manifest_digest
    ):
        raise MemoryGateALifecycleProofError("provider migration ledger evidence mismatched.")


def _validate_source_identity(plugin_id: str, name: str, version: str) -> tuple[str, str, str]:
    return (
        validate_identifier("plugin_id", plugin_id),
        validate_non_empty_string("name", name),
        validate_version(version),
    )


def _bounded_migration_sql(value: str) -> str:
    if not isinstance(value, str):
        raise MemoryGateALifecycleProofError("migration_sql must be a string.")
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise MemoryGateALifecycleProofError(
            "migration_sql must contain only Unicode scalar values."
        ) from exc
    if len(encoded) > MAX_PROOF_MIGRATION_SQL_BYTES:
        raise MemoryGateALifecycleProofError("migration_sql exceeds the proof limit.")
    return value


def _require_exact_directory(field_name: str, value: Path) -> Path:
    if not isinstance(value, Path):
        raise MemoryGateALifecycleProofError(f"{field_name} must be a Path.")
    if value.is_symlink() or not value.is_dir():
        raise MemoryGateALifecycleProofError(f"{field_name} must be a regular directory.")
    resolved = value.resolve()
    if value != resolved:
        raise MemoryGateALifecycleProofError(f"{field_name} must be an exact resolved path.")
    return resolved


def _require_exact_regular_file(field_name: str, value: Path) -> Path:
    if not isinstance(value, Path):
        raise MemoryGateALifecycleProofError(f"{field_name} must be a Path.")
    if value.is_symlink() or not value.is_file():
        raise MemoryGateALifecycleProofError(f"{field_name} must be a regular file.")
    resolved = value.resolve()
    if value != resolved:
        raise MemoryGateALifecycleProofError(f"{field_name} must be an exact resolved path.")
    return resolved


def _write_exclusive(path: Path, content: bytes) -> None:
    try:
        with path.open("xb") as output:
            output.write(content)
    except FileExistsError as exc:
        raise MemoryGateALifecycleProofError(f"proof file already exists: {path.name}.") from exc
