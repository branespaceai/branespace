"""Binding and identity proof for the test-only Memory Gate A database."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import stat
from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    connect_readonly_database,
)
from branespace.data_layer.sqlite.database.manager import (
    database_path as core_database_path,
)
from branespace.data_layer.sqlite.extensions.plugins.migrations import (
    AppliedPluginMigration,
    applied_plugin_migrations,
    plugin_database_path,
)
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
    PluginLifecycleState,
    PluginManifest,
)
from branespace.kernel.services.extensions.plugins.activation import (
    activation_statuses_from_events,
    manifest_contract_digest,
)
from tests.system.memory.acceptance.memory_gate_a_database_validation import (
    _DATABASE_BUSY_TIMEOUT_MS,
    _HEX_DIGITS,
    MEMORY_GATE_A_READ_MODE,
    MemoryGateADatabaseMode,
    _configure_connection_limits,
    _KnownDatabaseFailure,
    _pragma_integer,
    _required_sha256,
    _required_text,
)


@dataclass(frozen=True, slots=True)
class MemoryGateAProviderHandlerReference:
    provider_plugin_id: str
    provider_id: str
    artifact_digest: str
    handler_selector: str
    contract_digest: str
    operation_binding_digest: str

    def __post_init__(self) -> None:
        for field_name in ("provider_plugin_id", "provider_id", "handler_selector"):
            _required_text(field_name, getattr(self, field_name))
        for field_name in ("artifact_digest", "contract_digest", "operation_binding_digest"):
            _required_sha256(field_name, getattr(self, field_name))


@dataclass(frozen=True, slots=True)
class MemoryGateAMigrationEvidence:
    migration_path: str
    name: str
    checksum: str

    def __post_init__(self) -> None:
        for field_name in ("migration_path", "name"):
            _required_text(field_name, getattr(self, field_name))
        if (
            type(self.checksum) is not str
            or len(self.checksum) != 64
            or any(character not in _HEX_DIGITS for character in self.checksum)
        ):
            raise ValueError("checksum must be 64 lowercase hexadecimal characters.")


@dataclass(frozen=True, slots=True)
class MemoryGateADatabaseFileIdentity:
    device: int
    inode: int

    def __post_init__(self) -> None:
        if type(self.device) is not int or self.device < 0:
            raise ValueError("device must be a non-negative integer.")
        if type(self.inode) is not int or self.inode < 1:
            raise ValueError("inode must be a positive integer.")


@dataclass(frozen=True, slots=True)
class SealedMemoryGateADatabaseBinding:
    app_home: Path
    provider: MemoryGateAProviderHandlerReference
    plugin_version: str
    manifest_path: Path
    manifest_digest: str
    store_id: str
    generation: str
    database_path: Path
    database_identity: MemoryGateADatabaseFileIdentity
    migrations: tuple[MemoryGateAMigrationEvidence, ...]
    seal_digest: str

    def __post_init__(self) -> None:
        if not isinstance(self.app_home, Path) or not self.app_home.is_absolute():
            raise ValueError("app_home must be an absolute Path.")
        if type(self.provider) is not MemoryGateAProviderHandlerReference:
            raise TypeError("provider must be a MemoryGateAProviderHandlerReference.")
        for field_name in (
            "plugin_version",
            "store_id",
            "generation",
        ):
            _required_text(field_name, getattr(self, field_name))
        _required_sha256("manifest_digest", self.manifest_digest)
        _required_sha256("seal_digest", self.seal_digest)
        if not isinstance(self.manifest_path, Path) or not self.manifest_path.is_absolute():
            raise ValueError("manifest_path must be an absolute Path.")
        if not isinstance(self.database_path, Path) or not self.database_path.is_absolute():
            raise ValueError("database_path must be an absolute Path.")
        if type(self.database_identity) is not MemoryGateADatabaseFileIdentity:
            raise TypeError("database_identity must be a MemoryGateADatabaseFileIdentity.")
        if type(self.migrations) is not tuple or not self.migrations:
            raise ValueError("migrations must be a non-empty tuple.")
        if not all(type(item) is MemoryGateAMigrationEvidence for item in self.migrations):
            raise TypeError("migrations must contain MemoryGateAMigrationEvidence values.")


def seal_existing_memory_gate_a_database(
    *,
    app_home: Path,
    provider: MemoryGateAProviderHandlerReference,
    plugin_version: str,
    manifest_path: Path,
    manifest_digest: str,
    store_id: str,
    generation: str,
    expected_migrations: Iterable[MemoryGateAMigrationEvidence],
) -> SealedMemoryGateADatabaseBinding:
    """Verify and seal an already activated and migrated private database."""

    if type(provider) is not MemoryGateAProviderHandlerReference:
        raise TypeError("provider must be a MemoryGateAProviderHandlerReference.")
    try:
        normalized_home = app_home.expanduser().resolve(strict=True)
    except (AttributeError, OSError, RuntimeError) as exc:
        raise ValueError("app_home must already exist.") from exc
    normalized_plugin_version = _required_text("plugin_version", plugin_version)
    normalized_manifest_path = _normalize_existing_manifest_path(manifest_path)
    normalized_manifest_digest = _required_sha256("manifest_digest", manifest_digest)
    normalized_store = _required_text("store_id", store_id)
    normalized_generation = _required_text("generation", generation)
    migration_snapshot = tuple(expected_migrations)
    if not migration_snapshot or not all(
        type(item) is MemoryGateAMigrationEvidence for item in migration_snapshot
    ):
        raise TypeError(
            "expected_migrations must contain at least one MemoryGateAMigrationEvidence."
        )

    database_file = plugin_database_path(
        normalized_home,
        plugin_id=provider.provider_plugin_id,
    )
    try:
        database_file = database_file.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError("private database must already exist.") from exc
    identity = _read_database_file_identity(database_file)
    unsealed = SealedMemoryGateADatabaseBinding(
        app_home=normalized_home,
        provider=provider,
        plugin_version=normalized_plugin_version,
        manifest_path=normalized_manifest_path,
        manifest_digest=normalized_manifest_digest,
        store_id=normalized_store,
        generation=normalized_generation,
        database_path=database_file,
        database_identity=identity,
        migrations=migration_snapshot,
        seal_digest="sha256:" + ("0" * 64),
    )
    binding = SealedMemoryGateADatabaseBinding(
        **{
            field_name: getattr(unsealed, field_name)
            for field_name in unsealed.__dataclass_fields__
            if field_name != "seal_digest"
        },
        seal_digest=_database_binding_digest(unsealed),
    )
    _revalidate_binding_shape(binding)
    connection = _open_existing_database(binding, mode=MEMORY_GATE_A_READ_MODE)
    connection.close()
    return binding


def _open_existing_database(
    binding: SealedMemoryGateADatabaseBinding,
    *,
    mode: MemoryGateADatabaseMode,
) -> sqlite3.Connection:
    _revalidate_binding_shape(binding)
    _revalidate_database_path(binding, allow_rollback_journal=False)
    sqlite_mode = "ro" if mode == MEMORY_GATE_A_READ_MODE else "rw"
    try:
        connection = sqlite3.connect(
            f"{binding.database_path.as_uri()}?mode={sqlite_mode}",
            uri=True,
            isolation_level=None,
            timeout=_DATABASE_BUSY_TIMEOUT_MS / 1000,
            cached_statements=0,
        )
    except BaseException as exc:
        raise _KnownDatabaseFailure from exc
    try:
        connection.row_factory = sqlite3.Row
        connection.execute(f"PRAGMA busy_timeout = {_DATABASE_BUSY_TIMEOUT_MS}")
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA trusted_schema = OFF")
        if mode == MEMORY_GATE_A_READ_MODE:
            connection.execute("PRAGMA query_only = ON")
        _configure_connection_limits(connection)
        disable_extension = getattr(connection, "enable_load_extension", None)
        if disable_extension is not None:
            disable_extension(False)
        _revalidate_open_database(
            connection,
            binding=binding,
            allow_rollback_journal=False,
        )
        if _pragma_integer(connection, "foreign_keys") != 1:
            raise _KnownDatabaseFailure
        if mode == MEMORY_GATE_A_READ_MODE and _pragma_integer(connection, "query_only") != 1:
            raise _KnownDatabaseFailure
        return connection
    except BaseException as exc:
        connection.close()
        raise _KnownDatabaseFailure from exc


def _revalidate_open_database(
    connection: sqlite3.Connection,
    *,
    binding: SealedMemoryGateADatabaseBinding,
    allow_rollback_journal: bool,
) -> None:
    _revalidate_binding_shape(binding)
    _revalidate_database_path(binding, allow_rollback_journal=allow_rollback_journal)
    database_list = connection.execute("PRAGMA database_list").fetchall()
    main_databases = [row for row in database_list if row[1] == "main"]
    if len(main_databases) != 1 or any(
        row[1] != "main" and (row[1] != "temp" or row[2] != "") for row in database_list
    ):
        raise _KnownDatabaseFailure
    _sequence, database_name, database_path_value = main_databases[0]
    if database_name != "main" or type(database_path_value) is not str:
        raise _KnownDatabaseFailure
    if Path(database_path_value).resolve(strict=True) != binding.database_path:
        raise _KnownDatabaseFailure
    journal_mode = connection.execute("PRAGMA journal_mode").fetchone()
    if journal_mode is None or str(journal_mode[0]).casefold() != "delete":
        raise _KnownDatabaseFailure
    integrity = tuple(tuple(row) for row in connection.execute("PRAGMA integrity_check"))
    if integrity != (("ok",),):
        raise _KnownDatabaseFailure
    if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise _KnownDatabaseFailure
    _validate_migration_ledger(
        applied_plugin_migrations(connection),
        binding=binding,
    )


def _validate_migration_ledger(
    applied: tuple[AppliedPluginMigration, ...],
    *,
    binding: SealedMemoryGateADatabaseBinding,
) -> None:
    if len(applied) != len(binding.migrations):
        raise _KnownDatabaseFailure
    for sequence, (actual, expected) in enumerate(
        zip(applied, binding.migrations, strict=True),
        start=1,
    ):
        if (
            actual.sequence != sequence
            or actual.migration_path != expected.migration_path
            or actual.name != expected.name
            or actual.checksum != expected.checksum
            or actual.plugin_id != binding.provider.provider_plugin_id
            or actual.plugin_version != binding.plugin_version
            or actual.manifest_digest != binding.manifest_digest
            or type(actual.applied_at) is not str
            or not actual.applied_at
        ):
            raise _KnownDatabaseFailure


def _revalidate_binding_shape(binding: SealedMemoryGateADatabaseBinding) -> None:
    if type(binding) is not SealedMemoryGateADatabaseBinding:
        raise _KnownDatabaseFailure
    if _database_binding_digest(binding) != binding.seal_digest:
        raise _KnownDatabaseFailure
    derived_path = plugin_database_path(
        binding.app_home,
        plugin_id=binding.provider.provider_plugin_id,
    )
    try:
        resolved_path = derived_path.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise _KnownDatabaseFailure from exc
    if resolved_path != binding.database_path or derived_path != resolved_path:
        raise _KnownDatabaseFailure
    _revalidate_activation(binding)


def _revalidate_activation(binding: SealedMemoryGateADatabaseBinding) -> None:
    core_path = core_database_path(binding.app_home)
    try:
        with closing(connect_readonly_database(core_path)) as connection:
            lifecycle = SQLitePluginLifecycleStore(connection).get(
                binding.provider.provider_plugin_id
            )
            events = SQLiteEventStore(connection)
            activation_events = events.list_events_by_type(
                event_types=(
                    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
                )
            )
            statuses = activation_statuses_from_events(activation_events)
            status = statuses.get(binding.provider.provider_plugin_id)
            status_event = None if status is None else events.get_event(status.event_id)
            manifest_digest = _current_manifest_digest(binding.manifest_path)
    except BaseException as exc:
        raise _KnownDatabaseFailure from exc
    if (
        lifecycle is None
        or lifecycle.plugin_id != binding.provider.provider_plugin_id
        or lifecycle.version != binding.plugin_version
        or lifecycle.state is not PluginLifecycleState.ENABLED
        or lifecycle.manifest_path != str(binding.manifest_path)
        or manifest_digest != binding.manifest_digest
        or status is None
        or not status.activated
        or status.version != binding.plugin_version
        or status.manifest_path != str(binding.manifest_path)
        or status.manifest_digest != binding.manifest_digest
        or status.runtime_artifact_revision is not None
        or status_event is None
        or status_event.event_type != PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE
        or status_event.source != PLUGIN_EVENT_SOURCE
        or status_event.actor_id is not None
        or dict(status_event.payload)
        != {
            "manifest_digest": binding.manifest_digest,
            "manifest_path": lifecycle.manifest_path,
            "name": lifecycle.name,
            "plugin_id": binding.provider.provider_plugin_id,
            "provider_runtime_artifacts": [],
            "version": binding.plugin_version,
        }
    ):
        raise _KnownDatabaseFailure


def _normalize_existing_manifest_path(value: Path) -> Path:
    if not isinstance(value, Path) or not value.is_absolute():
        raise ValueError("manifest_path must be an absolute Path.")
    try:
        metadata = value.lstat()
        resolved = value.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError("manifest_path must be an existing regular file.") from exc
    if (
        resolved != value
        or stat.S_ISLNK(metadata.st_mode)
        or not stat.S_ISREG(metadata.st_mode)
        or metadata.st_nlink != 1
    ):
        raise ValueError("manifest_path must be one canonical regular file.")
    return value


def _current_manifest_digest(manifest_path_value: Path) -> str:
    try:
        manifest_path = manifest_path_value
        metadata = manifest_path.lstat()
        if (
            not manifest_path.is_absolute()
            or stat.S_ISLNK(metadata.st_mode)
            or not stat.S_ISREG(metadata.st_mode)
            or metadata.st_nlink != 1
            or manifest_path.resolve(strict=True) != manifest_path
            or metadata.st_size < 1
            or metadata.st_size > 1_048_576
        ):
            raise _KnownDatabaseFailure
        raw_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if type(raw_manifest) is not dict:
            raise _KnownDatabaseFailure
        return manifest_contract_digest(PluginManifest.from_mapping(raw_manifest))
    except _KnownDatabaseFailure:
        raise
    except BaseException as exc:
        raise _KnownDatabaseFailure from exc


def _manifest_path_digest(manifest_path: Path) -> str:
    return "sha256:" + hashlib.sha256(str(manifest_path).encode("utf-8")).hexdigest()


def _database_binding_digest(binding: SealedMemoryGateADatabaseBinding) -> str:
    payload = {
        "app_home": str(binding.app_home),
        "provider": {
            field_name: getattr(binding.provider, field_name)
            for field_name in binding.provider.__dataclass_fields__
        },
        "plugin_version": binding.plugin_version,
        "manifest_path": str(binding.manifest_path),
        "manifest_digest": binding.manifest_digest,
        "store_id": binding.store_id,
        "generation": binding.generation,
        "database_path": str(binding.database_path),
        "database_identity": {
            "device": binding.database_identity.device,
            "inode": binding.database_identity.inode,
        },
        "migrations": [
            {field_name: getattr(item, field_name) for field_name in item.__dataclass_fields__}
            for item in binding.migrations
        ],
    }
    encoded = json.dumps(payload, allow_nan=False, separators=(",", ":"), sort_keys=True)
    return "sha256:" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _revalidate_database_path(
    binding: SealedMemoryGateADatabaseBinding,
    *,
    allow_rollback_journal: bool,
) -> None:
    database_file = binding.database_path
    try:
        file_stat = database_file.lstat()
    except OSError as exc:
        raise _KnownDatabaseFailure from exc
    if (
        stat.S_ISLNK(file_stat.st_mode)
        or not stat.S_ISREG(file_stat.st_mode)
        or file_stat.st_nlink != 1
        or database_file.resolve(strict=True) != database_file
    ):
        raise _KnownDatabaseFailure
    identity = MemoryGateADatabaseFileIdentity(device=file_stat.st_dev, inode=file_stat.st_ino)
    if identity != binding.database_identity:
        raise _KnownDatabaseFailure
    parent = database_file.parent
    while parent != binding.app_home:
        try:
            parent_stat = parent.lstat()
        except OSError as exc:
            raise _KnownDatabaseFailure from exc
        if stat.S_ISLNK(parent_stat.st_mode) or not stat.S_ISDIR(parent_stat.st_mode):
            raise _KnownDatabaseFailure
        if parent.parent == parent:
            raise _KnownDatabaseFailure
        parent = parent.parent
    if parent != binding.app_home:
        raise _KnownDatabaseFailure
    try:
        home_stat = binding.app_home.lstat()
    except OSError as exc:
        raise _KnownDatabaseFailure from exc
    if stat.S_ISLNK(home_stat.st_mode) or not stat.S_ISDIR(home_stat.st_mode):
        raise _KnownDatabaseFailure
    if Path(f"{database_file}-wal").exists() or Path(f"{database_file}-shm").exists():
        raise _KnownDatabaseFailure
    if not allow_rollback_journal and Path(f"{database_file}-journal").exists():
        raise _KnownDatabaseFailure


def _read_database_file_identity(path: Path) -> MemoryGateADatabaseFileIdentity:
    file_stat = path.lstat()
    if (
        stat.S_ISLNK(file_stat.st_mode)
        or not stat.S_ISREG(file_stat.st_mode)
        or file_stat.st_nlink != 1
    ):
        raise ValueError("fixture database must be one regular, unlinked file.")
    return MemoryGateADatabaseFileIdentity(device=file_stat.st_dev, inode=file_stat.st_ino)
